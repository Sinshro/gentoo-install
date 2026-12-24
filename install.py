#!/usr/bin/env python3
"""Guided Gentoo amd64 installation from the official minimal live ISO."""
import argparse
import contextlib
import fcntl
import time
import threading
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

BASE = "https://distfiles.gentoo.org/releases/amd64/autobuilds/"
KEYS = "/usr/share/openpgp-keys/gentoo-release.asc"
CACHE = Path("/var/cache/gentoo-guided")
GIB = 1024**3


LOG = None


def status(message):
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ and message.startswith("["):
        print("\033[1;36m"+message+"\033[0m", flush=True)
    else:
        print(message, flush=True)
    if LOG:
        print(time.strftime("%H:%M:%S"), message, file=LOG, flush=True)


@contextlib.contextmanager
def session(c):
    global LOG
    folder = Path(tempfile.mkdtemp(prefix="gentoo-install-", dir="/var/log"))
    (folder/"profile.json").write_text(json.dumps(c, indent=2)+"\n")
    with (folder/"install.log").open("w") as log:
        LOG = log
        try:
            status("Log and profile: " + str(folder))
            yield
        except BaseException as exc:
            status(f"Stopped: {exc}. See {folder}/install.log")
            raise
        finally:
            LOG = None


def run(*args, **kwargs):
    if LOG is None or "stdout" in kwargs or "input" in kwargs:
        return sp.run(args, check=True, text=True, **kwargs)
    # Only child output is copied. Password input never goes through the logger.
    with sp.Popen(args, stdout=sp.PIPE, stderr=sp.STDOUT, text=True,
                  errors="replace", **kwargs) as proc:
        for line in proc.stdout:
            LOG.write(line)
            LOG.flush()
            print(line, end="", flush=True)
        if proc.wait():
            raise sp.CalledProcessError(proc.returncode, args)


def read(*args):
    return run(*args, stdout=sp.PIPE).stdout.strip()


def stage(init, desktop):
    variant = "stage3-amd64-" + ("desktop-" if desktop else "") + init
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        def fetch(name, dest):
            run("curl", "--proto", "=https", "-fsSL", "--retry", "3",
                "--connect-timeout", "20", "-o", dest, BASE + name)

        def verify(*args):
            run("gpgv", "--keyring", tmp + "/keys.gpg", *args)

        run("gpg", "--batch", "--dearmor", "-o", tmp + "/keys.gpg", KEYS)
        index = Path(tmp) / "latest"
        fetch("latest-" + variant + ".txt", index)
        signed = read("gpgv", "--keyring", tmp + "/keys.gpg", "--output", "-", index)
        match = re.search(r"^(\d{8}T\d{6}Z/" + variant +
                          r"-\d{8}T\d{6}Z\.tar\.xz) (\d+)\s*$",
                          signed, re.M)
        if not match:
            raise ValueError("Unknown stage index format")
        name, size = match.groups()
        archive = CACHE / Path(name).name
        sig = tmp + "/stage.asc"
        fetch(name + ".asc", sig)
        if not archive.exists() or archive.stat().st_size != int(size):
            print("Downloading", name, flush=True)
            part = tmp + "/stage"
            fetch(name, part)
            verify(sig, part)
            os.replace(part, archive)
        else:
            verify(sig, archive)
        return archive


def disks():
    cols = "PATH,TYPE,SIZE,RO,RM,MOUNTPOINTS,MODEL,SERIAL,PARTUUID,PARTTYPE,PTTYPE,FSTYPE,UUID,START,PARTN,LOG-SEC"
    items = json.loads(read("lsblk", "--tree", "-Jbo", cols))["blockdevices"]
    for item in items:
        serial = Path("/sys/class/block", Path(item["path"]).name, "serial")
        if not item["serial"] and serial.is_file():
            item["serial"] = serial.read_text().strip()
    return items


def inspect_disk(path, swap):
    disk = next((d for d in disks() if d["path"] == path), None)
    if not disk or disk["type"] != "disk" or disk["rm"] or disk["ro"]:
        raise ValueError("Select a writable, fixed whole disk")
    if disk["size"] < (swap + 17) * GIB:
        raise ValueError("Allow 17 GiB plus swap for the base system")
    for node in [disk] + disk.get("children", []):
        if any(node["mountpoints"]) or (node is not disk and
                (node["type"] != "part" or node.get("children"))):
            raise ValueError("Disk has mounted filesystems, swap or active mappings")
        block = Path("/sys/class/block") / Path(node["path"]).name
        if any((block / "holders").iterdir()):
            raise ValueError("Disk is in use")
    seq = Path("/sys/class/block", Path(path).name, "diskseq").read_text().strip()
    return disk, seq


def partitions(path, swap):
    prefix = path + ("p" if path[-1].isdigit() else "")
    return prefix+"1", prefix+"2", prefix+"3" if swap else None


def format_disk(path, swap, fs, expected, efi_mib=1024):
    if inspect_disk(path, swap) != expected:
        raise ValueError("Disk changed after review")
    run("sgdisk", "--zap-all", path)
    args = ["sgdisk", "-o", f"-n1:0:+{efi_mib}M", "-t1:ef00"]
    if swap:
        args += [f"-n3:-{swap}G:0", "-t3:8200"]
    run(*args, "-n2:0:0", "-t2:8300", path)
    run("partprobe", path)
    run("udevadm", "settle")
    efi, root, paging = partitions(path, swap)
    for device in (efi, root, paging):
        if device:
            run("wipefs", "--all", device)
    run("mkfs.fat", "-F32", efi)
    run("mkfs." + fs, "-F" if fs == "ext4" else "-f", root)
    if paging:
        run("mkswap", paging)


ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
LINUX_TYPE = "0fc63daf-8483-4772-8e79-3d69d8477de4"


def suitable_efi(part):
    return (part["type"] == "part" and not part["ro"] and bool(part.get("partuuid"))
            and part["parttype"] == ESP and part["fstype"] == "vfat")


def free_extent(disk, gib):
    path = disk["path"]
    start = int(read("sgdisk", "-F", path))
    last = int(read("sgdisk", "-E", path))
    unit = disk["log-sec"]
    end = start + gib*GIB//unit - 1 if gib else last
    if start <= 0 or end > last or (end-start+1)*unit < 16*GIB:
        raise ValueError(f"Largest unallocated block is {(last-start+1)*unit/GIB:.1f} GiB. "
                         "Allow 16 GiB or more. No existing partition will be shrunk.")
    return start, end


@contextlib.contextmanager
def shared_esp(path, readonly):
    with tempfile.TemporaryDirectory(dir="/mnt") as tmp:
        opts = "umask=0077,noexec,nosuid,nodev" + (",ro" if readonly else "")
        run("mount", "-t", "vfat", "-o", opts, path, tmp)
        try:
            if (Path(tmp)/"EFI/Gentoo").exists():
                raise ValueError("EFI/Gentoo already exists. Refusing to overwrite it.")
            if shutil.disk_usage(tmp).free < 32*1024**2:
                raise ValueError("The shared EFI partition needs 32 MiB free.")
            yield Path(tmp)
        finally:
            run("umount", tmp)


def advanced_target(c):
    disk, seq = inspect_disk(c["disk"], 0)
    if disk["pttype"] != "gpt" or "No problems found" not in read("sgdisk", "-v", c["disk"]):
        raise ValueError("Free space needs a healthy, existing GPT.")
    if not any(p["path"] == c["efi"] and suitable_efi(p) for p in disk.get("children", [])):
        raise ValueError("Choose an EFI system partition on the target disk.")
    if len(disk.get("children", [])) >= 128:
        raise ValueError("No standard GPT partition slot left.")
    disk["extent"] = free_extent(disk, c["root_gib"])
    run("fsck.fat", "-n", c["efi"])
    with shared_esp(c["efi"], True):
        pass
    return disk, seq


def partition_id(p):
    return tuple(p[k] for k in ("path", "partuuid", "parttype", "start", "size", "uuid"))


def prepare_storage(c, expected):
    if c["layout"] == "erase":
        format_disk(c["disk"], c["swap"], c["fs"], expected, c["efi_mib"])
        return partitions(c["disk"], c["swap"])
    if advanced_target(c) != expected:
        raise ValueError("Disk changed after review")
    if c["layout"] != "free":
        raise ValueError("Unknown storage mode")
    disk = expected[0]
    start, end = disk["extent"]
    before = {partition_id(p) for p in disk["children"]}
    number = next(i for i in range(1, 129) if all(p["partn"] != i for p in disk["children"]))
    run("sgdisk", f"-n{number}:{start}:{end}", f"-t{number}:8300", c["disk"])
    run("partprobe", c["disk"])
    run("udevadm", "settle")
    after, seq = inspect_disk(c["disk"], 0)
    parts = after["children"]
    added = [p for p in parts if partition_id(p) not in before]
    if (seq != expected[1] or len(added) != 1 or len(parts) != len(before)+1
            or added[0]["partn"] != number or added[0]["parttype"] != LINUX_TYPE
            or added[0]["start"]*512 != start*disk["log-sec"]
            or added[0]["size"] != (end-start+1)*disk["log-sec"]):
        raise ValueError("Unexpected GPT change. No partition formatted.")
    root = added[0]["path"]
    run("wipefs", "--all", root)
    run("mkfs."+c["fs"], "-F" if c["fs"] == "ext4" else "-f", root)
    return c["efi"], root, None


def bootloader(m, c):
    args = ["grub-install", "--target=x86_64-efi", "--efi-directory=/efi", "--no-nvram"]
    if c["layout"] == "erase":
        inside(m, *args, "--removable")
        loader = m/"efi/EFI/BOOT/BOOTX64.EFI"
    else:
        # Stage GRUB on root. Only the vendor directory goes onto the shared ESP.
        inside(m, *args, "--bootloader-id=Gentoo")
        loader = m/"efi/EFI/Gentoo/grubx64.efi"
    inside(m, "grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    menu = (m/"boot/grub/grub.cfg").read_text()
    if not loader.is_file() or not all(
            re.search(r"^\s*"+item+r"\s+", menu, re.M) for item in ("linux", "initrd")):
        raise ValueError("Missing EFI loader, kernel or initramfs entry")
    if c["layout"] != "erase":
        with shared_esp(c["efi"], False) as esp:
            shutil.copytree(loader.parent, esp/"EFI/Gentoo")
        status("UEFI boot file: /EFI/Gentoo/grubx64.efi")
        if c["register"] == "yes":
            register_boot(c)


def register_boot(c):
    # Create the entry separately, then append it without displacing the current OS.
    before = read("efibootmgr")
    order = re.search(r"^BootOrder: ([0-9A-Fa-f,]+)$", before, re.M)
    if not order:
        raise ValueError("Choose EFI file boot instead. Cannot read firmware boot order.")
    part = read("lsblk", "-dnro", "PARTN", c["efi"])
    run("efibootmgr", "--create-only", "--disk", c["disk"], "--part", part,
        "--label", "Gentoo", "--loader", r"\EFI\Gentoo\grubx64.efi")
    def entries(output):
        return set(re.findall(r"^Boot([A-Fa-f0-9]{4})\*?\s", output, re.M))
    new = entries(read("efibootmgr")) - entries(before)
    if len(new) != 1:
        raise ValueError("Unable to identify new EFI entry. Boot order left unchanged.")
    run("efibootmgr", "--bootorder", order[1]+","+new.pop())


def uuid(path):
    return read("blkid", "-s", "UUID", "-o", "value", path)


def stage_esp(m):
    # Gentoo checks that /efi is mounted during package merges. Use an
    # isolated FAT filesystem so no package can update another OS's loader.
    with tempfile.NamedTemporaryFile(dir=m) as image:
        image.truncate(128*1024**2)
        run("mkfs.fat", "-F32", image.name)
        run("mount", "-t", "vfat", "-o", "loop,umask=0077", image.name, m/"efi")


def mount_target(m, devices, fs, archive, shared):
    efi, root, paging = devices
    opts = "compress=zstd" if fs == "btrfs" else "defaults"
    run("mount", "-t", fs, "-o", opts, root, m)
    if archive:
        run("tar", "xpf", archive, "--xattrs", "--xattrs-include=*.*", "--numeric-owner", "-C", m)
    (m/"efi").mkdir(exist_ok=True)
    if shared:
        stage_esp(m)
    else:
        run("mount", "-o", "umask=0077", efi, m/"efi")
    table = (f"UUID={uuid(root)} / {fs} {opts} 0 {int(fs == 'ext4')}\n"
             f"UUID={uuid(efi)} /efi vfat umask=0077 0 2\n")
    if paging:
        table += f"UUID={uuid(paging)} none swap sw 0 0\n"
    (m/"etc/fstab").write_text(table)
    dns = m/"etc/resolv.conf"
    dns.unlink(missing_ok=True)
    shutil.copyfile("/etc/resolv.conf", dns)
    run("mount", "-t", "proc", "proc", m/"proc")
    for name in ("sys", "dev", "run"):
        run("mount", "--rbind" if name != "run" else "--bind", "/"+name, m/name)
        run("mount", "--make-rslave", m/name)


def inside(m, *args, **kw):
    run("chroot", m, "/usr/bin/env", "-i", "HOME=/root", "LANG=C.UTF-8",
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "TERM="+os.environ.get("TERM", "linux"), *args, **kw)


def retry_inside(m, *args):
    """Retry the failed Portage command without repeating disk setup."""
    while True:
        try:
            inside(m, *args)
            return
        except sp.CalledProcessError as exc:
            status(f"{args[0]} exited with code {exc.returncode}. Target remains mounted at {m}.")
            if LOG:
                status(f"Full output: {LOG.name}")
            if not sys.stdin.isatty() or input(
                    "Fix the problem in another terminal, then type retry. Enter stops: "
                    ).strip() != "retry":
                raise


def network_profiles():
    """Read only active, root-owned Ethernet/Wi-Fi keyfiles. Never print their data."""
    result = {}
    listing = read("nmcli", "-t", "-e", "no", "-f", "TYPE,FILENAME",
                   "connection", "show", "--active")
    for line in listing.splitlines():
        kind, _, filename = line.partition(":")
        if kind not in ("802-3-ethernet", "802-11-wireless"):
            continue
        path = Path(filename)
        if path.parent not in (Path("/etc/NetworkManager/system-connections"),
                               Path("/run/NetworkManager/system-connections")):
            raise ValueError("An active connection has no supported keyfile.")
        with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o077:
                raise ValueError("NetworkManager profile permissions are unsafe.")
            data = f.read()
        data = re.sub(rb"(?ms)^\[\.nmmeta\].*?(?=^\[|\Z)", b"", data)
        if b"[connection]" not in data or path.name in result:
            raise ValueError("Unreadable or duplicate network profile.")
        result[path.name] = data
    if not result:
        raise ValueError("No active NetworkManager Ethernet or Wi-Fi keyfile to copy.")
    return result


def write_network(m, profiles):
    folder = m/"etc/NetworkManager/system-connections"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in profiles.items():
        with open(folder/name, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
            out.write(data)
    status(f"Copied {len(profiles)} NetworkManager profile(s).")


DESKTOPS = {
    "none": ("Console only", []),
    "gnome": ("GNOME / GDM", ["gnome-base/gnome", "gnome-base/gdm"]),
    "kde": ("KDE Plasma / SDDM", ["kde-plasma/plasma-meta", "gui-apps/sddm", "kde-apps/konsole"]),
    "lxde": ("LXDE / LightDM (testing packages)", ["lxde-base/lxde-meta"]),
    "lxqt": ("LXQt / LightDM", ["lxqt-base/lxqt-meta"]),
    "xfce": ("Xfce / LightDM", ["xfce-base/xfce4-meta", "x11-terms/xfce4-terminal"]),
    "i3": ("i3 / LightDM", ["x11-wm/i3", "x11-misc/i3status", "x11-misc/dmenu", "x11-terms/xterm"]),
    "hyprland": ("Hyprland / Wayland / third-party hyproverlay",
                 ["gui-wm/hyprland", "x11-terms/kitty", "gui-apps/wofi"]),
}
X_SESSIONS = {
    "lxde": "startlxde",
    "lxqt": "startlxqt",
    "xfce": "startxfce4",
    "i3": "i3",
}
MANAGERS = {"kde": "sddm", "gnome": "gdm", **dict.fromkeys(X_SESSIONS, "lightdm")}


# Exact versions from Portage's amd64 LXDE dependency plan.
LXDE_KEYWORDS = """=lxde-base/lxpanel-0.10.1-r2 ~amd64
=lxde-base/lxde-meta-0.5.5-r8 ~amd64
=lxde-base/lxsession-0.5.7 ~amd64
=lxde-base/lxinput-0.3.5-r2 ~amd64
=x11-misc/pcmanfm-1.3.2-r2 ~amd64
=lxde-base/lxterminal-0.4.0_p20230917-r1 ~amd64
=x11-libs/libfm-1.3.2-r1 ~amd64
=lxde-base/lxde-common-0.99.2-r1 ~amd64
=lxde-base/lxtask-0.1.10 ~amd64
=lxde-base/lxrandr-0.3.2-r1 ~amd64
=lxde-base/lxde-icon-theme-0.5.1-r1 ~amd64
"""


def desktop_packages(m, c, emerge):
    desk = c["desktop"]
    if desk == "none":
        return
    if desk == "lxde":
        keywords = m/"etc/portage/package.accept_keywords"
        keywords.mkdir(exist_ok=True)
        (keywords/"guided-lxde").write_text(LXDE_KEYWORDS)
    atoms = list(DESKTOPS[desk][1]) + ["sys-apps/dbus"]
    if c["init"] == "openrc":
        atoms.append("sys-auth/elogind")
        if desk in MANAGERS:
            atoms.append("gui-libs/display-manager-init")
    if desk in X_SESSIONS:
        atoms += ["x11-base/xorg-server", "x11-apps/xinit",
                  "x11-misc/lightdm", "x11-misc/lightdm-gtk-greeter"]
    emerge(*atoms)


def configure_desktop(m, c):
    desk = c["desktop"]
    if desk == "none":
        return
    dm = MANAGERS.get(desk)
    if dm == "lightdm":
        sessions = m/"usr/share/xsessions"
        session = next((p.stem for p in sessions.glob("*.desktop")
                        if p.stem.lower() == desk), None)
        if not session:
            raise ValueError(f"No {desk} login session found in {sessions}")
        config = m/"etc/lightdm/lightdm.conf.d"
        config.mkdir(parents=True, exist_ok=True)
        (config/"90-gentoo-guided.conf").write_text(
            "[Seat:*]\ngreeter-session=lightdm-gtk-greeter\n"
            f"user-session={session}\n")
    if c["init"] == "openrc":
        for service in ("dbus", "elogind"):
            inside(m, "rc-update", "add", service, "default")
        if dm:
            (m/"etc/conf.d/display-manager").write_text(f'DISPLAYMANAGER="{dm}"\n')
            inside(m, "rc-update", "add", "display-manager", "default")
    elif dm:
        inside(m, "systemctl", "enable", dm+".service")
        inside(m, "systemctl", "set-default", "graphical.target")
    if desk in X_SESSIONS:
        command = X_SESSIONS[desk]
        if desk == "i3" and c["audio"] == "pipewire" and c["init"] == "openrc":
            command = "sh -c 'gentoo-pipewire-launcher & exec i3'"
        prefix = "dbus-run-session " if c["init"] == "openrc" else ""
        inside(m, "runuser", "-u", c["user"], "--", "sh", "-c",
               'printf "%s\\n" "$1" > "$HOME/.xinitrc"', "setup", f"exec {prefix}{command}")


# Regional Gentoo distfiles mirrors. The official CDN remains the fallback.
MIRRORS = {
    "auto": "",
    "africa": "https://gentoo.dimensiondata.com",
    "asia": "https://ftp.jaist.ac.jp/pub/Linux/Gentoo",
    "europe": "https://ftp.fau.de/gentoo",
    "middle-east": "https://sa.mirrors.cicku.me/gentoo",
    "north-america": "https://gentoo.osuosl.org",
    "oceania": "https://mirror.aarnet.edu.au/pub/gentoo",
    "south-america": "https://gentoo.c3sl.ufpr.br",
}
REPOS = {
    "guru": "Community-maintained packages",
    "steam-overlay": "Steam and game support",
    "science": "Scientific packages",
    "audio-overlay": "Audio production",
    "wayland-desktop": "Wayland utilities",
    "hyproverlay": "Hyprland stack",
    "librewolf": "LibreWolf browser",
    "linux-surface": "Microsoft Surface support",
    "gentoo-zh": "Chinese community packages",
    "kde": "KDE development packages",
}
AUDIO = {
    "default": "Use the selected profile's audio defaults",
    "pipewire": "PipeWire, WirePlumber and ALSA compatibility",
    "pulseaudio": "PulseAudio daemon and ALSA utilities",
    "alsa": "ALSA utilities only, desktops may pull in a server",
}
AUDIO_FLAGS = {
    "default": "",
    "alsa": "",
    "pipewire": "media-video/pipewire sound-server pipewire-alsa\n",
    "pulseaudio": ("media-video/pipewire -sound-server -pipewire-alsa\n"
                   "media-libs/libpulse X\nmedia-plugins/alsa-plugins pulseaudio\n"),
}
AUDIO_PACKAGES = {
    "default": [],
    "alsa": ["media-sound/alsa-utils"],
    "pipewire": ["media-video/pipewire", "media-video/wireplumber", "media-sound/alsa-utils"],
    "pulseaudio": ["media-sound/pulseaudio-daemon", "media-sound/alsa-utils"],
}


def configure_mirror(m, c):
    url = MIRRORS[c["mirror"]]
    if url:
        with (m/"etc/portage/make.conf").open("a") as out:
            print(f'GENTOO_MIRRORS="{url} https://distfiles.gentoo.org"', file=out)


def overlays(c):
    requested = c["repos"].split()
    if c["desktop"] == "hyprland" and "hyproverlay" not in requested:
        requested.append("hyproverlay")
    return requested


def enable_repos(m, c, emerge):
    names = overlays(c)
    if not names:
        return
    emerge("app-eselect/eselect-repository", "dev-vcs/git")
    for name in names:
        retry_inside(m, "eselect", "repository", "enable", name)
        retry_inside(m, "emaint", "sync", "-r", name)
    if c["desktop"] == "hyprland":
        keywords = m/"etc/portage/package.accept_keywords"
        keywords.mkdir(exist_ok=True)
        (keywords/"hyproverlay").write_text("*/*::hyproverlay ~amd64\n")


def configure_portage(m, c):
    portage = m/"etc/portage"
    with (portage/"make.conf").open("a") as out:
        print('FEATURES="${FEATURES} parallel-fetch"', file=out)
        print(f'MAKEOPTS="-j{c["jobs"]}"', file=out)
        if c["bootloader"] == "grub":
            print('GRUB_PLATFORMS="efi-64"', file=out)
        if c["tuning"] == "native":
            print('COMMON_FLAGS="-O2 -pipe -march=native"', file=out)
            print('CFLAGS="${COMMON_FLAGS}"\nCXXFLAGS="${COMMON_FLAGS}"', file=out)
        if c["buildpkg"] == "yes":
            print('FEATURES="${FEATURES} buildpkg"', file=out)
        print('USE="${USE} ' + c["use"] + '"', file=out)
    kernel = "sys-kernel/installkernel dracut grub\n"
    if c["bootloader"] == "systemd-boot":
        kernel = ("sys-apps/systemd boot kernel-install\n"
                  "sys-kernel/installkernel dracut systemd systemd-boot -grub\n")
    (portage/"package.use/guided").write_text(kernel + AUDIO_FLAGS[c["audio"]])


def cpu_flags(m, emerge):
    emerge("app-portage/cpuid2cpuflags")
    detected = read("chroot", m, "/usr/bin/cpuid2cpuflags").removeprefix("*/* ")
    if not re.fullmatch(r"CPU_FLAGS_X86:( [a-zA-Z0-9_.-]+)+", detected):
        raise ValueError("Unexpected cpuid2cpuflags output")
    (m/"etc/portage/package.use/00cpu-flags").write_text("*/* "+detected+"\n")
    status(detected)


def prepare_systemd_boot(m):
    root = (m/"etc/fstab").read_text().split()[0]
    if not root.startswith("UUID="):
        raise ValueError("Missing root UUID")
    (m/"etc/kernel").mkdir(exist_ok=True)
    (m/"etc/kernel/cmdline").write_text(f"root={root} rw\n")
    (m/"etc/cmdline.d").mkdir(exist_ok=True)
    link = m/"etc/cmdline.d/00-installkernel.conf"
    if not link.is_symlink():
        link.symlink_to("../kernel/cmdline")
    inside(m, "bootctl", "--esp-path=/efi", "--no-variables", "install")


def check_systemd_boot(m):
    esp = m/"efi"
    if not (esp/"EFI/BOOT/BOOTX64.EFI").is_file():
        raise ValueError("Missing systemd-boot EFI executable")
    root = (m/"etc/fstab").read_text().split()[0]
    for entry in (esp/"loader/entries").glob("*.conf"):
        body = entry.read_text()
        images = re.findall(r"^(linux|initrd)\s+(\S+)", body, re.M)
        if ("root="+root in body.split() and {k for k, _ in images} == {"linux","initrd"}
                and all((esp/path.lstrip("/")).is_file() for _,path in images)):
            (esp/"loader/loader.conf").write_text("timeout 4\neditor no\n")
            return
    raise ValueError("No boot entry references the installed root, kernel and initramfs")


def configure_time_audio(m, c):
    if c["init"] == "openrc":
        if c["ntp"] == "chrony":
            inside(m, "rc-update", "add", "chronyd", "default")
        if c["audio"] == "alsa" and (m/"etc/init.d/alsasound").exists():
            inside(m, "rc-update", "add", "alsasound", "boot")
    else:
        if c["ntp"] != "timesyncd":
            inside(m, "systemctl", "mask", "systemd-timesyncd.service")
        if c["ntp"] != "off":
            unit = "chronyd" if c["ntp"] == "chrony" else "systemd-timesyncd"
            inside(m, "systemctl", "enable", unit+".service")
        if c["audio"] == "pipewire":
            inside(m, "systemctl", "--global", "enable", "pipewire.socket",
                   "pipewire-pulse.socket", "wireplumber.service")


def package_limits(jobs):
    """Bound concurrent packages separately from per-package MAKEOPTS."""
    cores = len(os.sched_getaffinity(0))
    available = next((int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                      if line.startswith("MemAvailable:")), 0)
    # Reserve 1 GiB for the live environment, then budget 768 MiB per compiler.
    slots = max(1, (available - 1024**2) // (768 * 1024))
    parallel = max(1, min(4, jobs, cores // jobs, slots // jobs))
    return parallel, max(1, min(cores, slots, jobs * parallel) - 1)


def build_progress(m, stop):
    """Report numeric progress only, without replaying compiler output."""
    previous = {}
    while not stop.wait(10):
        current = {}
        for path in (m/"var/tmp/portage").glob("*/*/temp/build.log"):
            try:
                with path.open("rb") as log:
                    log.seek(max(0, os.fstat(log.fileno()).st_size - 32768))
                    matches = re.findall(rb"\[\s*(\d+)\s*(/\d+|%)\]", log.read())
                    position = log.tell()
            except OSError:
                continue
            current[path] = position
            if previous.get(path) != position:
                progress = b"".join(matches[-1]).decode() if matches else "installing"
                status(f"  {path.parents[1].name}  {progress}")
        previous = current


@contextlib.contextmanager
def watch_builds(m):
    stop = threading.Event()
    worker = threading.Thread(target=build_progress, args=(m, stop), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


def packages(m, c):
    portage = m/"etc/portage"
    configure_portage(m, c)
    adjustments = {"xfce": "dev-libs/libdbusmenu gtk3", "gnome": "net-libs/ngtcp2 gnutls"}
    if c["desktop"] in adjustments:
        (portage/"package.use/desktop-guided").write_text(adjustments[c["desktop"]]+"\n")
    flags = ["--getbinpkg"] if c["binary"] == "prefer" else []
    parallel, load = package_limits(c["jobs"])
    flags.extend([f"--jobs={parallel}", f"--load-average={load}"])
    status(f"Portage: up to {parallel} concurrent packages, {c['jobs']} build jobs each, load limit {load}.")
    def emerge(*atoms):
        status("Installing: " + " ".join(atoms))
        with watch_builds(m):
            retry_inside(m, "emerge", "--update", "--newuse", "--color=n", "--quiet-build=y", "--nospinner",
                         *flags, *atoms)

    if c["cpu_flags"] == "yes":
        cpu_flags(m, emerge)
    if c["desktop"] in ("kde", "gnome"):
        flavor = "plasma" if c["desktop"] == "kde" else "gnome"
        profile = "default/linux/amd64/23.0/desktop/"+flavor
        if c["init"] == "systemd":
            profile += "/systemd"
        inside(m, "eselect", "profile", "set", profile)
        emerge("--update", "--deep", "--newuse", "@world")
    base = ["sys-kernel/installkernel", "app-admin/sudo",
            "net-misc/" + c["network"], "sys-fs/dosfstools"]
    if c["bootloader"] == "grub":
        base.append("sys-boot/grub")
    if c["ntp"] == "chrony":
        base.append("net-misc/chrony")
    if c["tools"] == "yes":
        base.extend(["app-portage/gentoolkit", "app-portage/portage-utils", "app-portage/genlop"])
    if c["fs"] == "btrfs":
        base.append("sys-fs/btrfs-progs")
    if c["fs"] == "xfs":
        base.append("sys-fs/xfsprogs")
    if c["ssh"] == "yes":
        base.append("net-misc/openssh")
    if c["firmware"] == "yes":
        (portage/"package.license").mkdir(exist_ok=True)
        (portage/"package.license/guided").write_text("sys-kernel/linux-firmware @BINARY-REDISTRIBUTABLE\n")
        base.append("sys-kernel/linux-firmware")
    emerge(*base)
    if c["bootloader"] == "systemd-boot":
        prepare_systemd_boot(m)
    emerge("sys-kernel/" + c["kernel"])
    if AUDIO_PACKAGES[c["audio"]]:
        emerge(*AUDIO_PACKAGES[c["audio"]])
    enable_repos(m, c, emerge)
    extra = c["packages"].split()
    desktop_packages(m, c, emerge)
    if extra:
        emerge(*extra)


def disable_systemd_ssh(m):
    # Prevent first-boot presets and the local SSH socket generator from
    # activating sshd when the user opted out.
    for name in ("system-generators/systemd-ssh-generator", "system/sshd.socket",
                 "system/sshd.service"):
        path = m/"etc/systemd"/name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_symlink() or os.readlink(path) != "/dev/null":
            path.symlink_to("/dev/null")


def configure(m, c, hashed):
    etc = m/"etc"
    host, user = c["hostname"], c["user"]
    zone, lang, keys = c["timezone"], c["locale"], c["keymap"]
    (etc/"hostname").write_text(host+"\n")
    with (etc/"hosts").open("a") as hosts:
        print("127.0.1.1", host, file=hosts)
    (etc/"localtime").unlink(missing_ok=True)
    (etc/"localtime").symlink_to("../usr/share/zoneinfo/"+zone)
    (etc/"timezone").write_text(zone+"\n")
    (etc/"locale.gen").write_text(lang+" UTF-8\n")
    inside(m, "locale-gen")
    (etc/"env.d/02locale").write_text("LANG="+lang+"\n")
    inside(m, "env-update")
    network = "NetworkManager" if c["network"] == "networkmanager" else "dhcpcd"
    services = [network] + (["sshd"] if c["ssh"] == "yes" else [])
    if c["init"] == "openrc":
        if c["network"] == "networkmanager":
            inside(m, "rc-update", "add", "dbus", "default")
        (etc/"conf.d/hostname").write_text(f'hostname="{host}"\n')
        (etc/"conf.d/keymaps").write_text(f'keymap="{keys}"\n')
        for service in services:
            inside(m, "rc-update", "add", service, "default")
    else:
        if c["ssh"] == "no":
            disable_systemd_ssh(m)
        (etc/"locale.conf").write_text("LANG="+lang+"\n")
        (etc/"vconsole.conf").write_text("KEYMAP="+keys+"\n")
        inside(m, "systemctl", "enable", *[s+".service" for s in services])
    inside(m, "useradd", "-m", "-G", "wheel,audio,video", "-s", "/bin/bash", user)
    if c["root_mode"] == "separate":
        hashed, root_hash = hashed
    inside(m, "chpasswd", "-e", input=f"{user}:{hashed}\n")
    if c["root_mode"] == "separate":
        inside(m, "chpasswd", "-e", input=f"root:{root_hash}\n")
    else:
        inside(m, "passwd", "-l", "root")
    sudo = etc/"sudoers.d/10-wheel"
    sudo.parent.mkdir(exist_ok=True)
    sudo.write_text("%wheel ALL=(ALL:ALL) ALL\n")
    sudo.chmod(0o440)
    inside(m, "visudo", "-c")
    configure_desktop(m, c)
    configure_time_audio(m, c)
    if c["bootloader"] == "systemd-boot":
        check_systemd_boot(m)
    else:
        bootloader(m, c)


FIELDS = {
    "mirror": ("Mirror region", "auto", tuple(MIRRORS)),
    "bootloader": ("UEFI bootloader", "grub", ("grub", "systemd-boot")),
    "audio": ("Audio stack", "default", tuple(AUDIO)),
    "ntp": ("Network time sync", "chrony", ("chrony", "timesyncd", "off")),
    "repos": ("Additional repositories", "", ()),
    "tuning": ("Compiler tuning", "portable", ("portable", "native")),
    "cpu_flags": ("Detect CPU_FLAGS_X86", "no", ("no", "yes")),
    "buildpkg": ("Save local binary packages", "no", ("no", "yes")),
    "tools": ("Gentoo maintenance tools", "no", ("no", "yes")),
    "layout": ("Storage mode", "erase", ("erase", "free")),
    "efi": ("Existing FAT32 ESP", "", ()),
    "root_gib": ("Root size in GiB (0 = maximum)", 0, ()),
    "efi_mib": ("New ESP size in MiB", 1024, ()),
    "register": ("Append Gentoo boot entry", "yes", ("yes", "no")),
    "disk": ("Target disk", "", ()),
    "fs": ("Root filesystem", "ext4", ("ext4", "btrfs", "xfs")),
    "swap": ("Swap in GiB (0 disables)", 2, ()),
    "init": ("Init system", "openrc", ("openrc", "systemd")),
    "desktop": ("Desktop environment", "none", tuple(DESKTOPS)),
    "kernel": ("Distribution kernel", "gentoo-kernel-bin", ("gentoo-kernel-bin", "gentoo-kernel")),
    "binary": ("Binary packages", "prefer", ("prefer", "source")),
    "jobs": ("Parallel build jobs", min(os.cpu_count() or 1, 4), ()),
    "use": ("Additional USE flags", "", ()),
    "packages": ("Extra category/package atoms", "", ()),
    "firmware": ("Linux firmware (accept redistributable licenses)", "no", ("no","yes")),
    "copy_net": ("Copy active network profiles", "no", ("no", "yes")),
    "network": ("Networking", "dhcpcd", ("dhcpcd","networkmanager")),
    "ssh": ("Enable SSH server", "no", ("no","yes")),
    "hostname": ("Hostname", "gentoo", ()),
    "user": ("Administrator", "user", ()),
    "root_mode": ("Root account", "locked", ("locked", "separate")),
    "timezone": ("Time zone", "UTC", ()),
    "locale": ("UTF-8 locale", "en_US.UTF-8", ()),
    "keymap": ("Console keymap", "us", ()),
}
DEFAULTS = {k: v[1] for k,v in FIELDS.items()}
PATTERNS = {
    "efi": r"(?:/dev/[a-zA-Z0-9_-]+)?",
    "disk": r"/dev/[a-zA-Z0-9._-]+",
    "hostname": r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    "user": r"[a-z_][a-z_0-9-]{0,30}",
    "timezone": r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*",
    "locale": r"[a-z]{2,3}_[A-Z]{2}\.UTF-8",
    "keymap": r"[A-Za-z0-9_-]+",
    "use": r"-?[a-zA-Z0-9][a-zA-Z0-9_+.-]*",
    "packages": r"[a-zA-Z0-9][\w+.-]*/[a-zA-Z0-9][\w+.-]*",
}


def validate(c):
    if set(c) != set(FIELDS):
        raise ValueError("Unexpected or missing settings")
    for k, value in c.items():
        _, default, choices = FIELDS[k]
        if type(value) is not type(default) or (choices and value not in choices):
            raise ValueError("Invalid " + k)
        if k in PATTERNS:
            pattern = PATTERNS[k]
            if k in ("use", "packages"):
                values = value.split(" ") if value else []
            else:
                values = [value]
            if any(not re.fullmatch(pattern, v, re.ASCII) for v in values):
                raise ValueError("Invalid " + k)
    repos = c["repos"].split()
    if set(repos) - REPOS.keys() or len(set(repos)) != len(repos) or " ".join(repos) != c["repos"]:
        raise ValueError("Choose distinct repositories from the list.")
    if c["bootloader"] == "systemd-boot" and (c["init"] != "systemd" or c["layout"] != "erase" or c["efi_mib"] < 1024):
        raise ValueError("systemd-boot requires systemd, erase mode and at least 1024 MiB of EFI space.")
    if c["ntp"] == "timesyncd" and c["init"] != "systemd":
        raise ValueError("timesyncd requires systemd.")
    if c["copy_net"] == "yes" and c["network"] != "networkmanager":
        raise ValueError("Copying profiles requires NetworkManager. Disable copying first.")
    if c["layout"] == "erase" and c["efi"]:
        raise ValueError("Erase mode cannot specify existing partitions.")
    if c["disk"] in ("/dev/.", "/dev/.."):
        raise ValueError("Invalid disk")
    if not 256 <= c["efi_mib"] <= 4096 or (c["root_gib"] and c["root_gib"] < 16):
        raise ValueError("ESP size must be 256-4096 MiB. Root must be 0 or at least 16 GiB.")
    if c["user"] == "root" or not 1 <= c["jobs"] <= 256 or not 0 <= c["swap"] <= 4096:
        raise ValueError("Check user, jobs (1–256) and swap (0–4096)")


def storage_keys(c):
    modes = {"erase": ("efi_mib", "swap"), "free": ("efi", "root_gib", "register")}
    return ("disk", "layout", "fs") + modes[c["layout"]]


def plan(c):
    if c["layout"] == "erase":
        efi, root, paging = partitions(c["disk"], c["swap"])
        lines = ["Delete all partitions and data on "+c["disk"],
                 f"{efi}   {c['efi_mib']} MiB FAT32   /efi", f"{root}   remaining space   /   {c['fs']}"]
        if paging:
            lines.append(f"{paging}   {c['swap']} GiB swap")
    else:
        if not c["efi"]:
            raise ValueError("Select the EFI system partition first.")
        size = str(c["root_gib"])+" GiB" if c["root_gib"] else "all of it"
        lines = ["Keep existing partitions. No resizing or new swap.",
                 f"Add EFI/Gentoo/grubx64.efi to {c['efi']}",
                 f"Create {c['fs']} root in the largest unallocated block ({size})"]
    if c["desktop"] == "lxde":
        lines.append("ENABLE testing keywords for 11 specific LXDE package versions.")
    if c["desktop"] == "hyprland":
        lines.append("ENABLE third-party hyproverlay with testing keywords for this overlay.")
    if c["copy_net"] == "yes":
        lines.append("COPY active Ethernet/Wi-Fi profiles including stored credentials.")
    if c["repos"]:
        lines.append("ENABLE additional repositories: "+c["repos"])
    if c["tuning"] == "native" or c["cpu_flags"] == "yes":
        lines.append("CPU-specific packages may not run on another machine.")
    hidden = set(GROUPS["Storage"]) - set(storage_keys(c))
    lines += [f"{label}: {c[k]}" for k,(label,_,_) in FIELDS.items() if k not in hidden and c[k] != ""]
    return "\n".join(lines)


def describe(d):
    return f"{d['size']/GIB:.1f} GiB  {d['model'] or ''} {d['serial'] or ''}".strip()


GROUPS = {
    "Keyboard & region": ("keymap", "locale", "timezone"),
    "Storage": ("disk", "layout", "fs", "swap", "efi_mib", "efi", "root_gib", "register"),
    "System & boot": ("init", "bootloader", "kernel", "firmware"),
    "Desktop & audio": ("desktop", "audio"),
    "Portage": ("mirror", "binary", "jobs", "repos", "use", "packages", "tuning", "cpu_flags", "buildpkg", "tools"),
    "Network": ("hostname", "network", "copy_net", "ntp", "ssh"),
    "Accounts": ("user", "root_mode"),
}
HINTS = {
    "packages": "Space-separated atoms, e.g. app-editors/nano sys-process/htop",
    "use": "Space-separated flags, e.g. wifi -bluetooth",
    "timezone": "Zone name, e.g. UTC or Asia/Amman",
    "locale": "UTF-8 locale, e.g. en_US.UTF-8",
    "keymap": "Console layout, e.g. us or uk",
    "jobs": "Build jobs per package (1-256). Set 1 for serial builds.",
    "binary": "Prefer signed packages where compatible, or build from source.",
    "kernel": "gentoo-kernel-bin is prebuilt. gentoo-kernel builds locally.",
    "tuning": "Native uses -march=native. Portable is safer for VMs and shared builds.",
    "cpu_flags": "Detect the current CPU and enable its supported instruction sets?",
    "tools": "Install gentoolkit, portage-utils and genlop?",
    "buildpkg": "Save local builds in /var/cache/binpkgs? Uses extra disk space.",
    "init": "OpenRC or systemd? systemd-boot and timesyncd require systemd.",
    "register": "Append to UEFI boot order? No means boot the EFI file manually.",
    "root_gib": "Root size (16 GiB minimum, 0 uses the largest unallocated block)",
    "efi_mib": "EFI partition in MiB (256-4096)",
    "copy_net": "Copy active Wi-Fi/Ethernet settings and switch to NetworkManager?",
    "ssh": "Start the SSH server on every boot?",
}


def profile(path):
    data = json.loads(Path(path).read_text())
    if isinstance(data, dict) and data.get("root") == "":
        del data["root"]  # Older profiles included an unused partition field.
    if not isinstance(data, dict) or not data.keys() <= DEFAULTS.keys():
        raise ValueError("Unknown profile keys or invalid profile")
    result = DEFAULTS | data
    validate(dict(result, disk="/dev/example" if result["disk"] == "" else result["disk"]))
    return result


def dialog(title, *args):
    with tempfile.NamedTemporaryFile(mode="w") as rc:
        rc.write("use_colors = OFF\nuse_shadow = OFF\n")
        rc.flush()
        result = sp.run(["dialog", "--stdout", "--no-shadow", "--ascii-lines",
                         "--backtitle", "Gentoo installer    amd64 / UEFI",
                         "--title", title, *map(str, args)], text=True, stdout=sp.PIPE,
                        env=dict(os.environ, DIALOGRC=rc.name))
    if result.returncode == 0:
        return result.stdout
    if result.returncode not in (1, 255):
        raise ValueError("Dialog failed. Check terminal size and TERM.")


def search_row(rows, query, start, step=1):
    needle = query.casefold()
    for offset in range(1, len(rows)+1):
        index = (start + offset*step) % len(rows)
        if any(needle in field.casefold() for field in rows[index]):
            return index
    return None


HELP = {
    "Storage": "Choose the target disk and layout. Nothing is written here.",
    "Accounts": "Set the administrator password and choose how to handle root.",
    "Keyboard & region": "Set the keyboard layout, locale and time zone.",
    "System & boot": "Choose the init system, bootloader, kernel and firmware.",
    "Network": "Configure the hostname, connection, time sync and SSH.",
    "Desktop & audio": "Choose a desktop or window manager and audio system.",
    "Portage": "Set the mirror, packages, build options and repositories.",
    "Profiles": "Save or load settings. Passwords stay out of profiles.",
    "Run checks": "Verify the disk and download Stage 3 without partitioning.",
    "Review plan": "Inspect the plan. Accepting the review starts installation.",
}


def dashboard(c, hashed):
    pending = set()
    disk = f"{c['disk']} · {c['layout']} · {c['fs']}"
    if not c["disk"]:
        pending.add("Storage")
        disk = "Choose a disk"
    elif c["layout"] == "free" and not c["efi"]:
        pending.add("Storage")
        disk = c["disk"]+" · Choose EFI partition"
    if not hashed:
        pending.add("Accounts")
    n = len(pending)
    kernel = "Prebuilt kernel" if c["kernel"] == "gentoo-kernel-bin" else "Build kernel"
    boot = "GRUB" if c["bootloader"] == "grub" else "systemd-boot"
    init = "OpenRC" if c["init"] == "openrc" else "systemd"
    desktop = DESKTOPS[c["desktop"]][0].split(" / ")[0]
    audio = {"default": "Default audio", "pipewire": "PipeWire", "alsa": "ALSA",
             "pulseaudio": "PulseAudio"}.get(c["audio"], c["audio"])
    binary = "Prefer binaries" if c["binary"] == "prefer" else "Source only"
    return [
        ("Storage", disk),
        ("Accounts", c["user"]+" · Password set" if hashed else "Set admin password"),
        ("Keyboard & region", f"{c['keymap']} · {c['locale']} · {c['timezone']}"),
        ("System & boot", f"{init} · {boot} · {kernel}"),
        ("Network", f"{c['hostname']} · {c['network']} · SSH {'on' if c['ssh']=='yes' else 'off'}"),
        ("Desktop & audio", f"{desktop} · {audio}"),
        ("Portage", f"{binary} · {c['jobs']} jobs · {c['mirror'].capitalize()} mirror"),
        ("Profiles", "Save or load settings"),
        ("Run checks", "Disk, settings & Stage 3"),
        ("Review plan", f"{n} required item{'s' if n != 1 else ''} left" if n else "Ready to review"),
    ], pending


def draw_home(screen, rows, current, pending, cancel):
    import curses
    h, w = screen.getmaxyx()
    tall = h >= 36
    height, width = (36 if tall else 22), min(88, w-2)
    top, left = (h-height)//2, (w-width)//2
    normal = dim = edge = curses.A_NORMAL
    emphasis = curses.A_BOLD
    highlight = curses.A_BOLD
    screen.bkgd(" ", normal)
    screen.erase()

    def put(y, x, value, style=normal, limit=None):
        size = min(width-x-1, limit if limit is not None else width)
        if size > 0:
            screen.addstr(top+y, left+x, value[:size], style)

    def divider(y):
        put(y, 1, "─"*(width-2), edge)

    for y in range(1, height-1):
        screen.addstr(top+y, left, "│", edge)
        screen.addstr(top+y, left+width-1, "│", edge)
    for y, a, b in ((0, "┌", "┐"), (height-1, "└", "┘")):
        screen.addstr(top+y, left, a+"─"*(width-2)+b, edge)
    put(1, 3, " gentoo ", curses.A_REVERSE)
    put(1, 13, "Guided install", normal | curses.A_BOLD)
    if width >= 56:
        put(1, 29, "amd64 / UEFI", dim)
        put(1, width-12, "PREVIEW", dim)
    divider(3 if tall else 2)
    y = 4 if tall else 3
    for i, (name, detail) in enumerate(rows):
        if i in (0, 2, 7):
            title = {0: "REQUIRED", 2: "CONFIGURATION", 7: "ACTIONS"}[i]
            counter = f"{len(pending)} remaining" if i == 0 else ""
            put(y, 3, title, emphasis)
            put(y, 4+len(title), "─"*(width-8-len(title)-len(counter)), edge)
            put(y, width-3-len(counter), counter, dim)
            y += 1
        active = current == i and not cancel
        if active:
            put(y, 1, ">", highlight)
        if name in pending:
            put(y, 3, "!", highlight if active else emphasis)
        split = max(23, width*40//100)
        put(y, 5, name, highlight if active else normal)
        size = width-split-5
        if len(detail) > size:
            detail = detail[:size-3]+"..."
        put(y, split, detail, highlight if active else dim)
        put(y, width-4, ">", highlight if active else dim)
        y += 2 if tall else 1
    divider(height-6 if tall else height-5)
    put(height-5 if tall else height-4, 3, HELP[rows[current][0]], normal, width-6)
    y = height-2
    put(y, 3, "↑ ↓", emphasis)
    put(y, 7, "Move", dim)
    put(y, 14, "Enter", emphasis)
    put(y, 20, "Select", dim)
    put(y, 28, "Esc", emphasis)
    put(y, 31, ">Exit" if cancel else " Exit", highlight if cancel else dim)


def choose(title, text, rows, focus="", back="Back", *, searchable=False, pending=None):
    import curses

    def select(screen):
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        curses.set_escdelay(100)
        accent = warning = curses.A_BOLD
        selected = curses.A_BOLD
        current = next((i for i, (name, _) in enumerate(rows) if name == focus), 0)
        column = max(len(name) for name, _ in rows)
        query = None
        previous = ""
        missing = False
        cancel = False
        while True:
            height, width = screen.getmaxyx()
            if height < 10 or width < 40:
                raise ValueError("Enlarge the terminal to at least 80x24.")
            if pending is not None and height >= 22:
                count = len(rows)
                draw_home(screen, rows, current, pending, cancel)
            else:
                width = min(width - 2, 76)
                count = min(len(rows), height - 8)
                first = max(0, min(current - count // 2, len(rows) - count))
                top = (height - count - 7) // 2
                left = (screen.getmaxyx()[1] - width) // 2
                screen.erase()

                def line(y, value, style=curses.A_NORMAL, offset=0):
                    if offset < width:
                        screen.addnstr(top + y, left+offset, value, width-offset, style)

                line(0, f"Gentoo   /   {title}", accent)
                line(1, "-" * width)
                line(2, text, warning if any(w in text.lower() for w in ("format ", "erase ")) else curses.A_NORMAL)
                for i in range(first, first + count):
                    name, description = rows[i]
                    marker = ">" if current == i and not cancel else " "
                    y = 4+i-first
                    active = marker == ">"
                    row = f"{marker} {name:<{column}}   {description}"
                    style = selected if active else warning if name == "erase" else curses.A_NORMAL
                    line(y, row.ljust(width), style)
                line(count + 4, "-" * width)
                line(count + 5, f"  Enter  Select     Esc  {back}" if not cancel else f"> {back}    Tab  Return to list")
                if query is not None:
                    note = "No match" if missing else "Enter  Find    Esc  Cancel"
                    line(count+5, " "*width)
                    line(count+5, "/" + query[-(width-len(note)-4):] + "_", accent)
                    line(count+5, note, warning if missing else curses.A_NORMAL, width-len(note))
                elif previous and not cancel:
                    line(count+5, "  Enter  Select     n/N  Next/previous     /  Search     Esc  Menu")
            key = screen.getch()
            if query is not None:
                if key == 27:
                    current, query = origin, None
                elif key in (10, 13, curses.KEY_ENTER):
                    if not query and previous:
                        current = search_row(rows, previous, origin)
                    if not missing:
                        previous, query = query or previous, None
                else:
                    if key in (8, 127, curses.KEY_BACKSPACE):
                        query = query[:-1]
                    elif 32 <= key < 127:
                        query += chr(key)
                    else:
                        continue
                    match = search_row(rows, query, origin) if query else origin
                    missing = match is None
                    current = origin if missing else match
                continue
            if searchable and key == ord("/"):
                origin, query, missing, cancel = current, "", False, False
                continue
            if previous and key in (ord("n"), ord("N")):
                cancel = False
                current = search_row(rows, previous, current, 1 if key == ord("n") else -1)
                continue
            if key == 27:
                return None
            if key in (10, 13, curses.KEY_ENTER):
                return None if cancel else rows[current][0]
            if key in (9, curses.KEY_BTAB, curses.KEY_RIGHT, curses.KEY_LEFT):
                cancel = not cancel
                continue
            if key == curses.KEY_RESIZE:
                continue
            cancel = False
            if key in (curses.KEY_UP, curses.KEY_DOWN):
                current = (current + (1 if key == curses.KEY_DOWN else -1)) % len(rows)
            elif key in (curses.KEY_HOME, curses.KEY_END):
                current = 0 if key == curses.KEY_HOME else len(rows) - 1
            elif key in (curses.KEY_PPAGE, curses.KEY_NPAGE):
                current = max(0, min(len(rows)-1, current + (count if key == curses.KEY_NPAGE else -count)))
            elif 32 <= key < 127:
                for offset in range(1, len(rows) + 1):
                    index = (current + offset) % len(rows)
                    if rows[index][0].lower().startswith(chr(key).lower()):
                        current = index
                        break

    return curses.wrapper(select)


def action_style(line):
    if line.startswith(("ERASE ", "FORMAT ", "Delete all ")):
        return "danger"
    if line.startswith(("CREATE ", "COPY ", "ENABLE ")):
        return "warning"
    if line.startswith("KEEP "):
        return "keep"
    return "label" if ": " in line else "plain"


def show(title, content):
    import curses
    import textwrap

    def pager(screen):
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        curses.set_escdelay(100)
        attrs = dict(plain=0, label=curses.A_BOLD, keep=curses.A_BOLD,
                     danger=curses.A_BOLD, warning=curses.A_BOLD)
        top = 0
        while True:
            height, width = screen.getmaxyx()
            if height < 10 or width < 40:
                raise ValueError("Enlarge the terminal to at least 80x24.")
            screen.erase()
            page = height-5
            lines = [(line, action_style(raw)) for raw in content.splitlines()
                     for line in (textwrap.wrap(raw, width-4, replace_whitespace=False) or [""])]
            last = max(0, len(lines)-page)
            top = min(last, max(0, top))
            screen.addnstr(0, 2, title, width-4, attrs["label"])
            for i, (line, kind) in enumerate(lines[top:top+page], 2):
                split = line.index(": ")+1 if kind == "label" and ": " in line else len(line)
                screen.addstr(i, 2, line[:split], attrs[kind])
                if split < len(line):
                    screen.addstr(line[split:])
            screen.addnstr(height-2, 2, f"{min(top+page,len(lines))}/{len(lines)}    "
                           "Arrows/PgDn scroll    Enter starts install    Esc back", width-4)
            key = screen.getch()
            if key == 27:
                return False
            if key in (10, 13, curses.KEY_ENTER):
                return True
            top += {curses.KEY_UP:-1, curses.KEY_DOWN:1, curses.KEY_PPAGE:-page,
                    curses.KEY_NPAGE:page, curses.KEY_HOME:-top, curses.KEY_END:last}.get(key, 0)

    return curses.wrapper(pager)


def confirm(text):
    return dialog("Confirm", "--defaultno", "--yes-label", "Continue",
                  "--no-label", "Back", "--yesno", text, 14, 68) is not None


LAYOUTS = [
    ("erase", "Delete all data on the selected disk"),
    ("free", "Use unallocated space only"),
]


def storage_menu(c, pick_disk=True):
    path = c["disk"]
    if pick_disk or not path:
        opts = [(d["path"], describe(d)+f"  {len(d.get('children', []))} partitions")
                for d in disks() if d["type"] == "disk" and not d["rm"] and not d["ro"]]
        if not opts:
            raise ValueError("No writable fixed disks found")
        path = choose("Target disk", "Select the disk for Gentoo.", opts, path or opts[0][0])
        if not path:
            return False
    disk, _ = inspect_disk(path, 0)
    choice = choose("Storage mode", f"Choose how to use {path}.", LAYOUTS, c["layout"])
    if not choice:
        return False
    details = describe(disk)+"\n"+read("lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,LABEL", path)
    draft = c.copy()
    if path != c["disk"] or choice != c["layout"]:
        draft["efi"] = ""
    draft.update(disk=path, layout=choice)
    if choice == "free":
        if disk["pttype"] != "gpt":
            raise ValueError("Free space needs an existing GPT disk.")
        start, end = free_extent(disk, 0)
        details += f"\nLargest unallocated block: {(end-start+1)*disk['log-sec']/GIB:.2f} GiB"
        if draft["bootloader"] != "grub":
            if not confirm("Free space requires GRUB. Switch to GRUB?"):
                return False
            draft["bootloader"] = "grub"
    if not confirm(details+"\n"+dict(LAYOUTS)[choice]+"\nUse these settings?"):
        return False
    validate(draft)
    c.update(draft)
    return True


def select_efi(c):
    if not c["disk"]:
        raise ValueError("Choose a disk first.")
    disk, _ = inspect_disk(c["disk"], 0)
    options = [(p["path"], f"{p['size']/GIB:.2f} GiB   {p['fstype'] or 'unformatted'}   "
                           f"{p['partuuid'][:12]}") for p in disk.get("children", []) if suitable_efi(p)]
    if not options:
        raise ValueError("No FAT EFI system partition found.")
    return choose(FIELDS["efi"][0], "Add Gentoo boot files without formatting.", options, c["efi"])


# IANA zone.tab from the amd64 stage. Minimal media lacks a zoneinfo tree.
ZONES = {
    "Africa": (
        "Abidjan Accra Addis_Ababa Algiers Asmara Bamako Bangui Banjul Bissau Blantyre "
        "Brazzaville Bujumbura Cairo Casablanca Ceuta Conakry Dakar Dar_es_Salaam Djibouti Douala "
        "El_Aaiun Freetown Gaborone Harare Johannesburg Juba Kampala Khartoum Kigali Kinshasa "
        "Lagos Libreville Lome Luanda Lubumbashi Lusaka Malabo Maputo Maseru Mbabane Mogadishu "
        "Monrovia Nairobi Ndjamena Niamey Nouakchott Ouagadougou Porto-Novo Sao_Tome Tripoli "
        "Tunis Windhoek"
    ),
    "America": (
        "Adak Anchorage Anguilla Antigua Araguaina Argentina/Buenos_Aires Argentina/Catamarca "
        "Argentina/Cordoba Argentina/Jujuy Argentina/La_Rioja Argentina/Mendoza "
        "Argentina/Rio_Gallegos Argentina/Salta Argentina/San_Juan Argentina/San_Luis "
        "Argentina/Tucuman Argentina/Ushuaia Aruba Asuncion Atikokan Bahia Bahia_Banderas "
        "Barbados Belem Belize Blanc-Sablon Boa_Vista Bogota Boise Cambridge_Bay Campo_Grande "
        "Cancun Caracas Cayenne Cayman Chicago Chihuahua Ciudad_Juarez Costa_Rica Coyhaique "
        "Creston Cuiaba Curacao Danmarkshavn Dawson Dawson_Creek Denver Detroit Dominica Edmonton "
        "Eirunepe El_Salvador Fort_Nelson Fortaleza Glace_Bay Goose_Bay Grand_Turk Grenada "
        "Guadeloupe Guatemala Guayaquil Guyana Halifax Havana Hermosillo Indiana/Indianapolis "
        "Indiana/Knox Indiana/Marengo Indiana/Petersburg Indiana/Tell_City Indiana/Vevay "
        "Indiana/Vincennes Indiana/Winamac Inuvik Iqaluit Jamaica Juneau Kentucky/Louisville "
        "Kentucky/Monticello Kralendijk La_Paz Lima Los_Angeles Lower_Princes Maceio Managua "
        "Manaus Marigot Martinique Matamoros Mazatlan Menominee Merida Metlakatla Mexico_City "
        "Miquelon Moncton Monterrey Montevideo Montserrat Nassau New_York Nome Noronha "
        "North_Dakota/Beulah North_Dakota/Center North_Dakota/New_Salem Nuuk Ojinaga Panama "
        "Paramaribo Phoenix Port-au-Prince Port_of_Spain Porto_Velho Puerto_Rico Punta_Arenas "
        "Rankin_Inlet Recife Regina Resolute Rio_Branco Santarem Santiago Santo_Domingo Sao_Paulo "
        "Scoresbysund Sitka St_Barthelemy St_Johns St_Kitts St_Lucia St_Thomas St_Vincent "
        "Swift_Current Tegucigalpa Thule Tijuana Toronto Tortola Vancouver Whitehorse Winnipeg "
        "Yakutat"
    ),
    "Antarctica": (
        "Casey Davis DumontDUrville Macquarie Mawson McMurdo Palmer Rothera Syowa Troll Vostok"
    ),
    "Arctic": (
        "Longyearbyen"
    ),
    "Asia": (
        "Aden Almaty Amman Anadyr Aqtau Aqtobe Ashgabat Atyrau Baghdad Bahrain Baku Bangkok "
        "Barnaul Beirut Bishkek Brunei Chita Colombo Damascus Dhaka Dili Dubai Dushanbe Famagusta "
        "Gaza Hebron Ho_Chi_Minh Hong_Kong Hovd Irkutsk Jakarta Jayapura Jerusalem Kabul "
        "Kamchatka Karachi Kathmandu Khandyga Kolkata Krasnoyarsk Kuala_Lumpur Kuching Kuwait "
        "Macau Magadan Makassar Manila Muscat Nicosia Novokuznetsk Novosibirsk Omsk Oral "
        "Phnom_Penh Pontianak Pyongyang Qatar Qostanay Qyzylorda Riyadh Sakhalin Samarkand Seoul "
        "Shanghai Singapore Srednekolymsk Taipei Tashkent Tbilisi Tehran Thimphu Tokyo Tomsk "
        "Ulaanbaatar Urumqi Ust-Nera Vientiane Vladivostok Yakutsk Yangon Yekaterinburg Yerevan"
    ),
    "Atlantic": (
        "Azores Bermuda Canary Cape_Verde Faroe Madeira Reykjavik South_Georgia St_Helena Stanley"
    ),
    "Australia": (
        "Adelaide Brisbane Broken_Hill Darwin Eucla Hobart Lindeman Lord_Howe Melbourne Perth "
        "Sydney"
    ),
    "Europe": (
        "Amsterdam Andorra Astrakhan Athens Belgrade Berlin Bratislava Brussels Bucharest "
        "Budapest Busingen Chisinau Copenhagen Dublin Gibraltar Guernsey Helsinki Isle_of_Man "
        "Istanbul Jersey Kaliningrad Kirov Kyiv Lisbon Ljubljana London Luxembourg Madrid Malta "
        "Mariehamn Minsk Monaco Moscow Oslo Paris Podgorica Prague Riga Rome Samara San_Marino "
        "Sarajevo Saratov Simferopol Skopje Sofia Stockholm Tallinn Tirane Ulyanovsk Vaduz "
        "Vatican Vienna Vilnius Volgograd Warsaw Zagreb Zurich"
    ),
    "Indian": (
        "Antananarivo Chagos Christmas Cocos Comoro Kerguelen Mahe Maldives Mauritius Mayotte "
        "Reunion"
    ),
    "Pacific": (
        "Apia Auckland Bougainville Chatham Chuuk Easter Efate Fakaofo Fiji Funafuti Galapagos "
        "Gambier Guadalcanal Guam Honolulu Kanton Kiritimati Kosrae Kwajalein Majuro Marquesas "
        "Midway Nauru Niue Norfolk Noumea Pago_Pago Palau Pitcairn Pohnpei Port_Moresby Rarotonga "
        "Saipan Tahiti Tarawa Tongatapu Wake Wallis"
    ),
}
KEY_NAMES = {
    "us": "English (US)", "uk": "English (UK)", "de": "German",
    "fr": "French AZERTY", "es": "Spanish", "it": "Italian",
    "br-abnt2": "Portuguese (Brazil)", "trq": "Turkish Q", "jp106": "Japanese",
    "pl": "Polish", "ru": "Russian", "dvorak": "Dvorak",
}
CHOICE_FIELDS = ("keymap", "timezone", "mirror", "init", "bootloader", "kernel",
         "audio", "ntp", "repos", "tools")


def choose_keymap(current):
    names = {p.name.split(".map")[0] for p in Path("/usr/share/keymaps/i386").glob("*/*.map*")
             if re.fullmatch(r"[A-Za-z0-9_-]+\.map(?:\.gz)?", p.name)}
    rows = [(k,desc) for k,desc in KEY_NAMES.items() if not names or k in names]
    rows += [(k, "") for k in sorted(names - KEY_NAMES.keys())]
    return choose("Keyboard layout", "Installed console layout. / Search    Esc  Menu", rows, current, "Menu", searchable=True)


def choose_zone(current):
    area, _, town = current.partition("/")
    region = choose("Time zone", "Choose a region, then a location.",
                    [("UTC", "Coordinated Universal Time")]+[(k, "") for k in ZONES]+
                    [("Custom", "Type an IANA zone name")], area)
    if region is None or region == "UTC":
        return region
    if region == "Custom":
        return dialog("Time zone", "--inputbox", "Example: Asia/Amman", 8, 58, current)
    city = choose("Time zone / "+region, "Type a letter to jump. PgUp/PgDn scroll.",
                  [(k, "") for k in ZONES[region].split()], town if region == area else "")
    return region+"/"+city if city else None


def choose_repos(c):
    enabled = set(c["repos"].split())
    focus = "Done"
    while True:
        rows = [("Done", "Keep selection / official Gentoo repo always enabled")]
        for name, description in REPOS.items():
            locked = name == "hyproverlay" and c["desktop"] == "hyprland"
            mark = "required" if locked else "x" if name in enabled else " "
            rows.append((name, f"[{mark}] {description}"))
        name = choose("Additional repositories", "Enter toggles. Only enable repositories you trust.",
                      rows, focus, "Cancel")
        if name is None:
            return None
        if name == "Done":
            return " ".join(sorted(enabled))
        if name != "hyproverlay" or c["desktop"] != "hyprland":
            enabled.symmetric_difference_update({name})
        focus = name


def settings_choice(c, key):
    if key == "keymap":
        return choose_keymap(c[key])
    if key == "timezone":
        return choose_zone(c[key])
    if key == "repos":
        return choose_repos(c)
    label, _, options = FIELDS[key]
    descriptions = {
        "mirror": {k: v.removeprefix("https://") or "Gentoo CDN" for k,v in MIRRORS.items()},
        "init": {"openrc": "OpenRC services", "systemd": "systemd services"},
        "bootloader": {"grub": "GRUB / both storage modes",
                       "systemd-boot": "systemd / erase mode, 1024 MiB ESP minimum"},
        "kernel": {"gentoo-kernel-bin": "Prebuilt distribution kernel",
                   "gentoo-kernel": "Compile distribution kernel from source"},
        "ntp": {"chrony": "Chrony / OpenRC or systemd", "timesyncd": "systemd only",
                "off": "No automatic time synchronization"},
        "audio": AUDIO,
    }
    hint = HINTS.get(key, "Choose one")
    if key == "mirror":
        hint = "Portage downloads. The Gentoo CDN remains available."
    return choose(label, hint, [(item,descriptions.get(key,{}).get(item,"")) for item in options], c[key])


def edit_choice(c, key):
    value = settings_choice(c, key)
    if value is None:
        return False
    candidate = dict(c, **{key:value})
    if key == "init" and value == "openrc" and (c["bootloader"] == "systemd-boot" or c["ntp"] == "timesyncd"):
        if not confirm("Use GRUB and replace timesyncd with Chrony for OpenRC?"):
            return False
        candidate["bootloader"] = "grub"
        if c["ntp"] == "timesyncd":
            candidate["ntp"] = "chrony"
    if key == "bootloader" and value == "systemd-boot" and c["layout"] == "erase":
        if c["init"] != "systemd" or c["efi_mib"] < 1024:
            if not confirm("Switch to systemd and allocate at least 1024 MiB for the ESP?"):
                return False
            candidate.update(init="systemd", efi_mib=max(1024, c["efi_mib"]))
    validate(dict(candidate, disk=candidate["disk"] or "/dev/example"))
    c.update(candidate)
    return True


def edit(c, key):
    if key in CHOICE_FIELDS:
        edit_choice(c, key)
        return
    label, default, choices = FIELDS[key]
    if key in ("disk", "layout"):
        storage_menu(c, pick_disk=key == "disk")
        return
    if key == "efi":
        value = select_efi(c)
    elif key == "desktop":
        rows = []
        ids = {}
        for ident, (description, _atoms) in DESKTOPS.items():
            name, _, detail = description.partition(" / ")
            ids[name] = ident
            rows.append((name, detail or "No graphical desktop"))
        current = DESKTOPS[c[key]][0].split(" / ")[0]
        value = ids.get(choose(label, "Choose a desktop or window manager", rows, current))
        if value == "hyprland" and not confirm("Enable the third-party hyproverlay repository and its testing packages for Hyprland?"):
            return
    elif choices:
        value = choose(label, HINTS.get(key, "Choose one"),
                       [(item, "current" if item == c[key] else "") for item in choices], c[key])
    else:
        value = dialog(label, "--inputbox", HINTS.get(key, label), 9, 68, c[key])
        if value is not None:
            value = int(value) if type(default) is int else value.strip()
            if key in ("use", "packages"):
                value = " ".join(value.split())
    if value is not None:
        candidate = dict(c, **{key: value})
        if key == "copy_net" and value == "yes":
            count = len(network_profiles())
            if not confirm(f"Use NetworkManager and copy {count} active Ethernet/Wi-Fi profile(s), "
                           "including any saved credentials, to the new system?"):
                return
            candidate["network"] = "networkmanager"
        validate(dict(candidate, disk=candidate["disk"] or "/dev/example"))
        c.update(candidate)


def password_hash(password, repeat):
    if not password or any(ch in password for ch in "\r\n\0"):
        raise ValueError("Enter a nonempty, single-line password.")
    if password != repeat:
        raise ValueError("Passwords do not match.")
    hashed = run("mkpasswd", "-m", "yescrypt", "-s", input=password+"\n",
                 stdout=sp.PIPE).stdout.strip()
    if not hashed.startswith("$y$"):
        raise ValueError("Password hashing failed.")
    return hashed


def user_menu(c, saved):
    draft = c.copy()
    hashed, root_hash = saved if isinstance(saved, tuple) else (saved, None)
    focus = "Username"
    while True:
        rows = [("Username", draft["user"]),
                ("Password", "Set" if hashed else "Not set"),
                ("Root account", "Separate password" if draft["root_mode"] == "separate" else "Locked"),
                ]
        if draft["root_mode"] == "separate":
            rows.append(("Root password", "Set" if root_hash else "Not set"))
        rows.append(
                ("Confirm", "Save accounts and return to main menu"))
        key = choose("Accounts", "Administrator with sudo access. Esc discards edits.",
                     rows, focus, "Cancel")
        if key is None:
            return saved
        focus = key
        try:
            if key == "Username":
                previous = draft["user"]
                edit(draft, "user")
                if previous != draft["user"]:
                    hashed = None
                    focus = "Password"
            elif key == "Root account":
                draft["root_mode"] = "separate" if draft["root_mode"] == "locked" else "locked"
                root_hash = None
            elif key in ("Password", "Root password"):
                box = ("--insecure", "--passwordbox")
                first = dialog(key, *box, "Enter password", 8, 58)
                if first is None:
                    continue
                repeat = dialog("Confirm "+key.lower(), *box, "Repeat password", 8, 58)
                if repeat is None:
                    continue
                if key == "Password":
                    hashed = password_hash(first, repeat)
                else:
                    root_hash = password_hash(first, repeat)
                focus = "Confirm"
            elif key == "Confirm":
                if not hashed or (draft["root_mode"] == "separate" and not root_hash):
                    focus = "Password" if not hashed else "Root password"
                    raise ValueError("Set the "+focus.lower()+" before confirming.")
                c.update(user=draft["user"], root_mode=draft["root_mode"])
                return (hashed, root_hash) if root_hash else hashed
        except ValueError as exc:
            dialog("Accounts", "--msgbox", str(exc), 0, 0)


def menu(c):
    hashed = None
    focus = "Storage"
    section = None
    while True:
        try:
            if section:
                rows = [(key, f"{FIELDS[key][0][:31]:31} {str(c[key])[:16] or '-'}")
                        for key in (storage_keys(c) if section == "Storage" else GROUPS[section])]
                hint = "Enter edits a value. Esc returns."
                if section == "Storage":
                    rows.append(("Confirm", "Keep settings and return to main menu"))
                    hint = "Confirm saves settings only. Disk changes require final review."
                key = choose(section, hint, rows, focus)
                if key is None or key == "Confirm":
                    focus, section = section, None
                else:
                    focus = key
                    edit(c, key)
                continue
            rows, pending = dashboard(c, hashed)
            key = choose("Installation", "Enter selects. Esc exits.", rows, focus, "Exit", pending=pending)
            if key is None:
                sys.exit(0)
            focus = key
            if key == "Accounts":
                hashed = user_menu(c, hashed)
            elif key in GROUPS:
                if len(GROUPS[key]) == 1:
                    edit(c, GROUPS[key][0])
                    continue
                if key == "Storage" and not storage_menu(c):
                    continue
                section, focus = key, "fs" if key == "Storage" else GROUPS[key][0]
            elif key == "Profiles":
                action = choose("Profiles", "No passwords are stored.",
                                [("Save", "Create new file"), ("Load", "Replace current settings")])
                if action:
                    path = dialog(action, "--inputbox", "JSON path", 8, 58, "gentoo.json")
                    if path and action == "Save":
                        with open(path, "x") as file:
                            json.dump(c, file, indent=2)
                        dialog("Saved", "--msgbox", path, 0, 0)
                    elif path:
                        c.update(profile(path))
                        hashed = None
            elif key == "Run checks":
                run("clear")
                verify_settings(c)
                input("Press Enter to return.")
            elif key == "Review plan":
                if "Storage" in pending:
                    focus = "Storage"
                    raise ValueError("Complete the disk and partition settings in Storage.")
                if not hashed:
                    focus = "Accounts"
                    raise ValueError("Open Accounts and confirm the administrator password first.")
                validate(c)
                reviewed_target = preflight(c)
                disk, _ = reviewed_target
                if not show("Review / arrows scroll", describe(disk)+"\n"+
                     read("lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE", c["disk"])+"\n\n"+plan(c)):
                    continue
                return hashed, reviewed_target
        except (OSError, ValueError, sp.CalledProcessError) as e:
            dialog("Check settings", "--msgbox", str(e), 0, 0)


def preflight(c):
    if os.geteuid() != 0 or os.uname().machine != "x86_64" or not Path(KEYS).exists():
        raise ValueError("Run as root on a Gentoo amd64 live ISO")
    firmware = Path("/sys/firmware/efi/efivars")
    secure = list(firmware.glob("SecureBoot-*"))
    if not firmware.is_dir() or any(p.read_bytes()[4:] != b"\0" for p in secure):
        raise ValueError("Boot in UEFI mode with Secure Boot disabled")
    for tool in ("partprobe", "sgdisk", "wipefs", "mkfs."+c["fs"], "mkfs.fat", "mkswap", "blkid",
                 "udevadm", "mount", "umount", "tar", "chroot", "gpg", "gpgv", "curl"):
        if not shutil.which(tool):
            raise ValueError("Missing "+tool)
    if c["copy_net"] == "yes":
        network_profiles()
    if c["layout"] != "erase":
        if c["register"] == "yes" and not re.search(r"^BootOrder: [0-9A-Fa-f,]+$", read("efibootmgr"), re.M):
            raise ValueError("No EFI boot order. Disable boot entry registration.")
        return advanced_target(c)
    target = inspect_disk(c["disk"], c["swap"])
    if target[0]["size"] < (16+c["swap"])*GIB + (c["efi_mib"]+4)*1024**2:
        raise ValueError("Disk too small for EFI, swap and 16 GiB root.")
    return target


def check_stage(archive, c):
    files = read("tar", "tf", archive).splitlines()
    if not any(f.endswith("/share/zoneinfo/"+c["timezone"]) for f in files):
        raise ValueError("Unknown timezone")
    for file, pattern in (("usr/share/i18n/SUPPORTED", c["locale"]+" UTF-8"),
                          ("etc/passwd", c["user"]+":")):
        name = next((f for f in files if f.removeprefix("./") == file), None)
        if not name:
            raise ValueError("Missing stage file "+file)
        lines = read("tar", "xOf", archive, name).splitlines()
        if file == "etc/passwd":
            if any(line.startswith(pattern) for line in lines):
                raise ValueError("Administrator name already in use")
        elif pattern not in lines:
            raise ValueError("Unsupported locale")
    if not any(Path("/usr/share/keymaps").rglob(c["keymap"]+".map*")):
        raise ValueError("Keymap missing from live ISO")


def verify_settings(c):
    if not c["disk"]:
        raise ValueError("Choose a target disk under Storage first.")
    validate(c)
    target = preflight(c)
    status("Checking signed stage and settings before changing disk...")
    archive = stage(c["init"], c["desktop"] != "none")
    check_stage(archive, c)
    status("Checks passed. Target disk unchanged.")
    return target, archive


def install(c, hashed=None, reviewed_target=None):
    target, archive = verify_settings(c)
    if reviewed_target is not None and target != reviewed_target:
        raise ValueError("The disk changed after review. Reopen Storage and review the target again.")
    print(plan(c), "\n", describe(target[0]))
    run("lsblk", c["disk"])
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Installation requires an interactive terminal")
    while not hashed:
        password = getpass.getpass("Password for "+c["user"]+" (empty cancels): ")
        if not password:
            sys.exit("Cancelled before partitioning")
        try:
            hashed = password_hash(password, getpass.getpass("Repeat password: "))
        except ValueError as exc:
            print(exc)
    if c["root_mode"] == "separate" and not isinstance(hashed, tuple):
        first = getpass.getpass("Root password (empty cancels): ")
        if not first:
            sys.exit("Cancelled before partitioning")
        hashed = (hashed, password_hash(first, getpass.getpass("Repeat root password: ")))
    profiles = network_profiles() if c["copy_net"] == "yes" else {}
    print(plan(c), "\n", describe(target[0]))
    m = Path(tempfile.mkdtemp(prefix="gentoo-", dir="/mnt"))
    try:
        status("[1/5] Partitioning")
        devices = prepare_storage(c, target)
        status("[2/5] Installing stage")
        mount_target(m, devices, c["fs"], archive, c["layout"] != "erase")
        configure_mirror(m, c)
        status("[3/5] Syncing repository")
        retry_inside(m, "emerge-webrsync")
        status("[4/5] Installing packages and kernel")
        packages(m, c)
        status("[5/5] Configuring system and "+c["bootloader"])
        if profiles:
            write_network(m, profiles)
        configure(m, c, hashed)
    finally:
        if m.is_mount():
            run("umount", "-R", m)
        m.rmdir()
    if c["audio"] == "pipewire" and c["init"] == "openrc":
        status("For sessions without XDG autostart, run gentoo-pipewire-launcher as your user.")
    if c["desktop"] in X_SESSIONS:
        status("LightDM will start at boot. Use startx as a console fallback.")
    if c["desktop"] == "hyprland":
        status("After console login run " + ("dbus-run-session " if c["init"] == "openrc" else "")+"start-hyprland")
    status("Installed. Remove live media and boot the target disk. Log in as "+c["user"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, help="Load JSON settings")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--menu", action="store_true", help="Open the settings list (default)")
    mode.add_argument("--plan", action="store_true", help="Print layout without touching hardware")
    mode.add_argument("--defaults", action="store_true", help="Print a JSON template")
    mode.add_argument("--check", action="store_true", help="Verify live environment, target and Stage 3 without partitioning")
    mode.add_argument("--install", action="store_true", help="Skip menus and install after password entry")
    args = parser.parse_args()
    if args.defaults:
        print(json.dumps(DEFAULTS, indent=2))
        return
    c = profile(args.profile) if args.profile else DEFAULTS.copy()
    if args.plan:
        validate(c)
        print(plan(c))
        return
    if args.check:
        verify_settings(c)
        return
    hashed = reviewed_target = None
    if not args.install:
        hashed, reviewed_target = menu(c)
        run("clear")
    with open("/run/gentoo-guided.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("An install is already running.")
        with session(c):
            install(c, hashed, reviewed_target)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sp.CalledProcessError, EOFError, KeyboardInterrupt) as error:
        sys.exit(f"Stopped. {error or 'Interrupted'}")
