<p align="center">
  <img src="assets/logo.png" alt="Gentoo installer logo" width="240">
</p>

<h1 align="center">gentoo-install</h1>

<p align="center">A practical, customizable guided installer for Gentoo Linux.</p>

<p align="center">
  <a href="#try-it">Get started</a> ·
  <a href="#command-line-options">Command-line options</a> ·
  <a href="#save-and-load-profiles">Profiles</a> ·
  <a href="TESTING.md">Testing</a>
</p>

A single Python script for the official Gentoo amd64 minimal LiveCD, based on the [Gentoo Handbook](https://wiki.gentoo.org/wiki/Handbook:Main_Page) and its [AMD64 installation chapters](https://wiki.gentoo.org/wiki/Handbook:AMD64/Full/Installation). This is an independent project.

The video configuration tested in a VM uses amd64 UEFI, OpenRC, GRUB, a prebuilt kernel, Btrfs, KDE Plasma and SDDM. See [test results and coverage](TESTING.md) for the other tested configurations. Back up the target before installing on hardware.

## Try it

Boot the ISO in UEFI mode with Secure Boot disabled. Connect to the internet. Use a disposable VM first. Run these commands as root from a terminal of at least 80×24.

```sh
python3 install.py
```

### Download from GitHub

Run from the live ISO as root. This command downloads a specific published version of the installer.

```sh
curl -fL --retry 3 -o install.py https://raw.githubusercontent.com/Sinshro/gentoo-install/eb1f107e64177b41339e663bd95519d14cec1986/install.py && python3 install.py
```

This downloads the single installer file and opens its interactive menu. Pinning the commit gives viewers the same installer even after the project changes. Update the commit ID when you want to publish a newer installer version.

The guided install menu tracks incomplete Storage and Accounts settings. Edit sections in any order. The footer explains the highlighted row.

The menus use monochrome text. Bright white text and a `>` mark the selection and bold text marks warnings. Use arrows and Enter to edit settings. Esc returns to the previous menu. Tab switches between the list and the back or exit action.

1. Choose the keyboard layout and time zone under **Keyboard & region**. Set the mirror under **Portage**.
2. Open **Storage**, select a target disk, then choose **erase** or **free**. Check its size and partitions. Choose **Confirm** at the bottom to keep the settings and return to the main menu. This leaves the disk untouched.
3. Configure **System & boot**, **Portage**, **Network** and **Desktop & audio**.
4. **Profiles** saves or loads a JSON file. Loading a partial profile resets unspecified fields to their defaults.
5. **Run checks** validates the live environment and target and downloads and verifies the signed stage without partitioning. It also checks locale, time zone, keymap and user availability. It does not resolve Portage dependencies.
6. **Accounts** lets you edit the administrator username and enter a nonempty password twice. Choose Confirm to keep the account for this install. Esc discards edits. Loading a profile clears the password.
7. **Review plan** displays existing partitions and the proposed layout. Review the plan, then press Enter to start installation or go back to edit.

Profiles contain no passwords. The live filesystem is temporary, so copy profiles off the LiveCD before rebooting. In the keyboard layout list, press `/` and type to search; press Enter to finish searching, then Enter again to select. Use `n` and `N` for the next and previous match.

## Settings

- **Keyboard and time zone** choose the installed Linux console keymap and a region and city. The live console, SSH client and graphical keyboard layouts are unchanged. For Amman, pick Asia, then Amman. Custom accepts an IANA time zone.
- **Mirror** sets GENTOO_MIRRORS for Portage with the [Gentoo CDN](https://distfiles.gentoo.org/) as fallback. The signed stage and binary package host remain unchanged. Regional endpoints come from the [Gentoo mirror list](https://api.gentoo.org/mirrors/distfiles.xml).
- **Bootloader** defaults to GRUB. This installer supports systemd-boot on systemd with automatic storage and an ESP of at least 1024 MiB. It uses bootctl, dracut and kernel-install, then checks the boot entry and its referenced kernel and initramfs. Shared EFI partitions use GRUB.
- **Audio** can follow the desktop profile, install PipeWire with WirePlumber, install PulseAudio or add ALSA utilities. Desktop dependencies can bring in a sound server even with ALSA selected. On OpenRC, use gentoo-pipewire-launcher for sessions without XDG autostart. The generated i3 session starts it automatically.
- **NTP** defaults to Chrony. Choose systemd-timesyncd on systemd, or turn network time off.
- **Additional repositories** is a multi-select list. Enter toggles an entry. Select Done to accept. Only enable repositories you trust. Use a space-separated list of names in the JSON repos field. Repositories sync through eselect-repository and emaint. Enabling a repository does not globally accept unstable packages. Hyprland enables testing keywords for hyproverlay only.
- **Portage** also offers native compiler tuning, CPU_FLAGS_X86 detection via cpuid2cpuflags, local package retention via FEATURES=buildpkg and a toolkit with gentoolkit, portage-utils and genlop. These are opt-in. Native builds and CPU flags use the processor visible to the LiveCD. Leave them off for portable images. Buildpkg consumes additional disk space.

## Storage

Back up important data first. Check the model, serial number, partition sizes and filesystems in Review. Pressing Enter in Review starts installation without another prompt.

| Mode | What changes |
| --- | --- |
| erase | Deletes all data on the selected disk and creates EFI, root and optional swap partitions. |
| free | Creates a root partition in the largest unallocated block. Enter a size in GiB or use 0 for the entire block. |

Free requires a healthy GPT disk with an existing FAT EFI system partition that has 32 MiB free. Allow at least 16 GiB of contiguous unallocated space for root, more for desktop builds. The installer does not shrink partitions or create swap in this mode. Mounted partitions, active swap or active mappings on the disk block installation.

To preserve an existing system, first make unallocated space using the existing OS, shut it down fully and boot the Gentoo ISO in UEFI mode. Pick **Storage → free**, select the disk, then select its existing ESP. Never choose erase for this workflow. Existing files in the ESP stay in place. An existing EFI/Gentoo directory blocks installation. Only the new EFI/Gentoo directory is copied from the temporary FAT filesystem. The existing OS remains accessible through the firmware boot menu. Its entry is not added to GRUB.

**Append Gentoo boot entry** uses efibootmgr to add Gentoo at the end of the existing boot order. Choose no to leave firmware variables alone, then use Boot From File and select `EFI/Gentoo/grubx64.efi`. The included dual-boot.json illustrates a layout on a larger, already partitioned disk. Inspect its plan with `python3 install.py --profile dual-boot.json --plan`. Adapt it to your actual disk before installing.

## Sessions and network

Choose **Desktop & audio**. LXDE, LXQt, Xfce and i3 start LightDM at boot with the selected session. Console login with `startx` remains available as a fallback. KDE Plasma uses SDDM and GNOME uses GDM. Hyprland enables the third-party [hyproverlay](https://wiki.gentoo.org/wiki/Hyprland) and testing packages from that repository. Start it with `start-hyprland` under systemd or `dbus-run-session start-hyprland` under OpenRC. It needs suitable graphics support. The installer targets amd64.

**Network → copy_net → yes** switches to NetworkManager and copies active Ethernet and Wi-Fi keyfiles, including stored credentials, with root-only permissions. Disabled by default. Only keyfiles in the live system's /etc or /run NetworkManager directories are supported. External certificates, user keyring secrets, VPNs and inactive profiles are not copied. Device names must match after boot. The exported JSON stores only the choice, never the connection data.

## Command-line options

Run these from the directory containing `install.py`. Options beginning with `--` tell the script what to do; they are optional. You do not need to use any options for a normal guided install. Run `python3 install.py --help` to see the built-in help.

| Option | What it does |
| --- | --- |
| `--help` | Print the available options and exit. |
| `--menu` | Open the interactive menu. This is the default when no mode is specified. |
| `--profile FILE` | Load settings from a JSON profile. Combine with a mode below, or omit the mode to edit them in the menu. |
| `--defaults` | Print a full JSON template and exit. Redirect it to a file to edit it. |
| `--plan` | Print the proposed layout and settings without inspecting or writing disks. This is not a safety check. |
| `--check` | Check the live environment, disk, settings and signed Stage 3 without partitioning. Requires root, the live ISO and internet access; it may download the stage. |
| `--install` | Skip the menu, run checks, print the plan and prompt for passwords, then immediately start installation. Requires an interactive root terminal. |

Choose only one of `--menu`, `--defaults`, `--plan`, `--check` and `--install`. `--profile` can be combined with a mode, but `--defaults` always prints built-in defaults and ignores the profile. Without a profile, the built-in defaults apply; the default disk is empty and must be set before checks or installation. For example:

```sh
python3 install.py --help
python3 install.py --profile my.json             # Load settings and open the menu
python3 install.py --profile my.json --plan      # Show the plan only
python3 install.py --profile my.json --check     # Check without partitioning
```

**`--install` can erase the selected disk without a separate confirmation.** Use `--plan`, inspect the actual disk with `lsblk`, and run `--check` first. For most users the menu and its Review screen are easier to inspect. In either path, once installation starts, do not start a new run on a partially installed disk unless you intend to partition it again.

## Save and load profiles

A profile is a JSON file containing installation settings, useful for repeating a configuration or editing settings before opening the menu. It does not include passwords. Disk paths such as `/dev/vda` may be different on another machine; always check them before installing.

### Using the menu

1. Set the options you want, then select **Profiles → Save**.
2. Enter a path such as `/root/gentoo.json`. Save creates a new file and fails if that path already exists; choose a new name instead of overwriting.
3. To restore it, select **Profiles → Load** and enter its path. Loading replaces the current settings, fills missing fields with defaults, and clears any passwords already entered. Go back to **Accounts** and set the password again.
4. Review Storage and **Review plan** before installing. Copy the file to persistent storage before rebooting, since the live environment is temporary.

You can also start directly with a saved profile:

```sh
python3 install.py --profile /root/gentoo.json
```

### Creating or editing JSON

Generate a complete template, then open it in an editor available on the live system:

```sh
python3 install.py --defaults > my.json
nano my.json
python3 install.py --profile my.json --plan
python3 install.py --profile my.json --check
python3 install.py --profile my.json
```

The `>` operator writes the output into `my.json` and **overwrites an existing file**. JSON uses double quotes for keys and text values, numbers without quotes, and commas between entries but not after the final entry. Yes/no options are strings such as `"yes"`, not JSON booleans. Unknown keys and invalid values are rejected. A partial profile is allowed: omitted fields use the built-in defaults, including `layout: erase`. Review the resulting plan carefully.

The included [example.json](example.json) is a partial profile for `/dev/vda`; [dual-boot.json](dual-boot.json) demonstrates free-space mode with an existing EFI partition. Both paths are examples, not automatic disk detection. When using the single-file GitHub download, these examples are not downloaded; get them from the repository or generate `my.json` as above.

```sh
python3 install.py --profile example.json --plan
python3 install.py --profile dual-boot.json --plan
```

### Profile fields

These are the JSON keys accepted by the current installer. Use `--defaults` for the actual defaults on the current machine; the default `jobs` value depends on the CPU count.

| Field | Values and meaning |
| --- | --- |
| `disk` | Whole disk path, for example `/dev/vda` or `/dev/nvme0n1`. Required for checks and installation. |
| `layout` | `erase` destroys the selected disk; `free` creates root in existing unallocated space. |
| `fs` | Root filesystem: `ext4`, `btrfs`, or `xfs`. Btrfs uses zstd compression. |
| `swap` | Swap size in GiB for erase mode; `0` disables it. |
| `efi_mib` | New EFI partition size in MiB in erase mode, from 256 to 4096. |
| `efi` | Existing EFI partition path for free mode, such as `/dev/vda1`; leave empty in erase mode. |
| `root_gib` | Root size in GiB in free mode; `0` uses the largest unallocated block, otherwise at least 16. |
| `register` | `yes` or `no`: append a Gentoo firmware boot entry in free mode. |
| `init` | `openrc` or `systemd`. |
| `bootloader` | `grub` or `systemd-boot`; systemd-boot requires systemd, erase mode and an EFI partition of at least 1024 MiB. |
| `kernel` | `gentoo-kernel-bin` for a prebuilt kernel, or `gentoo-kernel` to build it locally. |
| `firmware` | `yes` or `no`: install redistributable Linux firmware. |
| `desktop` | `none`, `gnome`, `kde`, `lxde`, `lxqt`, `xfce`, `i3`, or `hyprland`. LXDE uses testing keywords for specific packages; Hyprland uses a third-party overlay. |
| `audio` | `default`, `pipewire`, `pulseaudio`, or `alsa`. |
| `hostname` | Lowercase hostname, for example `gentoo`. |
| `network` | `dhcpcd` or `networkmanager`. |
| `copy_net` | `yes` or `no`: copy supported active NetworkManager connections; requires `networkmanager`. |
| `ntp` | `chrony`, `timesyncd`, or `off`; timesyncd requires systemd. |
| `ssh` | `yes` or `no`: enable the SSH server. |
| `user` | Administrator username, for example `user`. |
| `root_mode` | `locked` disables root password login; `separate` prompts for a separate root password. |
| `timezone` | IANA name such as `UTC` or `Asia/Amman`. |
| `locale` | UTF-8 locale such as `en_US.UTF-8`. |
| `keymap` | Installed console keymap such as `us` or `uk`. |
| `mirror` | `auto`, `africa`, `asia`, `europe`, `middle-east`, `north-america`, `oceania`, or `south-america`. |
| `binary` | `prefer` uses compatible binary packages when available; `source` builds from source. Kernel selection is separate. |
| `jobs` | Build jobs per package, from 1 to 256. `1` selects serial builds. |
| `repos` | Space-separated repository names from the menu, for example `"guru science"`. |
| `use` | Space-separated USE flags, for example `"wifi -bluetooth"`. |
| `packages` | Space-separated category/package atoms, for example `"app-editors/nano sys-process/htop"`. |
| `tuning` | `portable` or `native` compiler tuning. Native builds target the current CPU. |
| `cpu_flags` | `yes` or `no`: detect CPU_FLAGS_X86 on this machine. |
| `buildpkg` | `yes` or `no`: keep locally built binary packages; uses extra disk space. |
| `tools` | `yes` or `no`: install gentoolkit, portage-utils and genlop. |

Extra USE flags and packages are resolved by Portage during installation; unavailable packages or incompatible settings can stop it. Parallel fetching is enabled, and the installer selects up to four simultaneous package builds based on CPU availability, RAM and the jobs setting. This cannot cap memory used by one build.

## How it works

The script checks the target, verifies the signed stage index and archive with LiveCD release keys, checks locale and account settings, and rechecks disk identity before writing. It extracts Stage 3, writes UUID-based fstab entries, prepares the chroot, runs emerge-webrsync, installs packages and generates GRUB configuration. In automatic mode GRUB uses the EFI fallback path without modifying firmware boot order. After success, remove the ISO and boot the installed disk. No automatic reboot occurs.

## During installation

Each run creates a private directory under `/var/log/gentoo-install-*` on the live system. It holds `profile.json` and `install.log`. The installer prints the path at startup. Follow it with `tail -f /var/log/gentoo-install-XXXX/install.log` using the actual directory name. Copy files you need before rebooting.

If a repository sync or package installation fails, the installer keeps the target mounted and prints its location. Check the log and fix network or package settings from another terminal. Type `retry` to repeat just that command. Pressing Enter instead stops and unmounts. This retry works only while the installer is running. Starting a fresh install repeats partitioning when you start it.

## Test coverage

See [TESTING.md](TESTING.md) for verified VM configurations and remaining hardware coverage.

## SSH on systemd

Choosing SSH off masks the systemd SSH generator, sshd.socket and sshd.service. This also disables the local Unix socket. To enable the network server later on a system with OpenSSH installed, run `sudo systemctl unmask sshd.service` and `sudo systemctl enable --now sshd.service`. The socket and local generator can stay masked.
