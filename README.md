<p align="center">
  <img src="assets/logo-transparent.png" alt="Gentoo installer logo" width="240">
</p>

<h1 align="center">gentoo-install</h1>
<p align="center">A practical, customizable guided installer for Gentoo Linux.</p>
<p align="center"><a href="#getting-started">Get started</a> · <a href="#storage">Storage</a> · <a href="docs/reference.md">Profiles and CLI</a> · <a href="TESTING.md">Testing</a></p>

A single Python script for the official Gentoo amd64 minimal LiveCD, based on the [Gentoo Handbook](https://wiki.gentoo.org/wiki/Handbook:Main_Page). This is an independent project.

## Getting started

**Requirements:** An amd64 machine booted from the official Gentoo minimal LiveCD in UEFI mode, Secure Boot disabled, an internet connection, and a root terminal of at least 80 × 24. The installer requires a writable fixed disk. For erase mode, allow at least 17 GiB plus the selected swap size; the EFI partition and at least 16 GiB for root must also fit. Desktop installations need more space.

**Back up important data before installing.** Erase mode deletes all data on the selected disk. Review the disk model, size, serial number and proposed partitions carefully: accepting the final review starts installation without another confirmation.

Download and run the current version from GitHub:

```sh
curl -fL https://github.com/Sinshro/gentoo-install/raw/main/install.py -o install.py && python3 install.py
```

1. Choose **Storage**, select the disk and configure its layout. Confirming the storage settings does not write to the disk.
2. Set the administrator username and password in **Accounts**. You can lock root password login or set a separate root password.
3. Configure **Keyboard & region**, **System & boot**, **Network**, **Desktop & audio**, and **Portage** as needed.
4. Run **Run checks** to validate settings and download and verify the signed Stage 3 without partitioning. This does not resolve all package dependencies.
5. Open **Review plan** and verify the disk and settings. Accepting the review starts installation. When it finishes, remove the live media and boot the installed system.

The installer prefers compatible binary packages by default. For all settings, see the [settings guide](docs/settings.md). To save or load a configuration or use options such as `--plan`, see the [command-line and profile reference](docs/reference.md).

## Storage

| Mode | What changes |
| --- | --- |
| `erase` | Deletes everything on the selected disk and creates EFI, root and optional swap partitions. |
| `free` | Creates a root partition in the largest unallocated block on an existing GPT disk. It does not shrink partitions or create swap. |

Free mode requires an existing FAT EFI system partition with at least 32 MiB free and at least 16 GiB of contiguous unallocated space for root. Create the free space beforehand and fully shut down the existing operating system. Select its EFI partition in the installer; existing files remain in place, but an existing `EFI/Gentoo` directory blocks installation. The existing OS remains accessible through the firmware boot menu; it is not added to GRUB.

In free mode, **Append Gentoo boot entry** adds an entry at the end of the firmware boot order. If disabled, use firmware boot-from-file and select `EFI/Gentoo/grubx64.efi`. Mounted partitions, active swap or active mappings on the target disk block installation.

## Desktop and network

KDE Plasma uses SDDM, GNOME uses GDM, and LXDE, LXQt, Xfce and i3 use LightDM. LXDE enables testing keywords for specific packages. Hyprland uses the third-party hyproverlay and starts from a console with `start-hyprland` on systemd or `dbus-run-session start-hyprland` on OpenRC. Suitable graphics support is required.

**Network → copy_net → yes** switches to NetworkManager and copies active Ethernet and Wi-Fi keyfiles, including stored credentials, with root-only permissions. Only keyfiles in the live system's NetworkManager directories under `/etc` or `/run` are supported; external certificates, keyring secrets, VPNs and inactive profiles are not copied.

On systemd, choosing SSH off masks the SSH generator, socket and service. To enable the network server later with OpenSSH installed, run `sudo systemctl unmask sshd.service` followed by `sudo systemctl enable --now sshd.service`.

## During installation

The installer prints a private `/var/log/gentoo-install-*` directory containing its log and profile. Copy files you need before rebooting the live system. If a repository sync or package installation fails, the installer leaves the target mounted while it waits: fix the issue in another terminal and type `retry`, or press Enter to stop and unmount. A new installation starts the storage procedure again and may erase or repartition the disk according to its settings.

The script verifies signed Stage 3 files and checks disk identity before writing. In erase mode GRUB uses the EFI fallback path without changing firmware boot order. See [TESTING.md](TESTING.md) for tested configurations and remaining coverage.

## License

Licensed under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-only).
