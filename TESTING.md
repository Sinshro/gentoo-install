# Installer test results

Tests performed on 24 December 2026 using libvirt/KVM and the Gentoo amd64 minimal ISO dated 20 December 2026.

## Results

| Test | Result |
| --- | --- |
| Automated regression suite | 38 tests pass, including desktop managers under both init systems, root account modes, SSH settings, all audio and time service choices, keyboard search, profile validation, storage checks and retry handling. |
| LXDE, OpenRC, ext4, GRUB | Boots to LightDM. Graphical login opens LXDE. An authenticated `sudo id` returns root. |
| Erase with ext4, Btrfs and XFS | Each filesystem formats, mounts and accepts a test file. Mounted disks are rejected by the installer. |
| Unallocated space | A new 16 GiB root partition is created. SHA-256 checks of both existing partitions match before and after. |
| Keyboard search | Typing `/uk` selects the UK layout in the running menu. |
| Account menu | Password entry displays asterisks. A three-character password can be confirmed and saved. |
| Network profile copying | Captures the active LiveCD Ethernet profile and writes the copy with mode 0600. |
| KDE, OpenRC, Btrfs, GRUB | Installed from an empty disk and boots to SDDM. Plasma Wayland login works. Separate root and sudo authentication, NetworkManager, SSH, UK console keymap, Asia/Amman timezone and a PipeWire audio sink were verified. |
| Console, systemd, XFS, systemd-boot | Boots through systemd-boot 261.2. Console login and authenticated sudo work with the test password `123`. DHCP, SSH and timesyncd are active. No failed systemd units. Root is locked. HTTPS access succeeds. |
| Regional mirrors | All seven configured mirror URLs return HTTP 200. This checks reachability, without benchmarking or verifying every file. |
| Additional repositories | All ten offered names are present in Gentoo's current repository index. Repository contents and every package in them were not installed. |
| Repeated package installation | Running `emerge --update --newuse --getbinpkg` for installed sudo and dhcpcd finishes without reinstalling them. A PipeWire dependency check also selects no rebuild when flags match. |

The LXDE test resumed an interrupted package installation. KDE and systemd tests start from empty target partitions and call the installer's installation function in a terminal with predefined test settings.

## Fixes found during testing

- Clear filesystem signatures on newly formatted partitions. Replacing ext4 with Btrfs previously left competing signatures, which made `blkid` fail. Free-space mode clears only its newly created root partition.
- Accept UEFI firmware that has no Secure Boot capability and therefore exposes no `SecureBoot` variable. Continue rejecting legacy BIOS, enabled Secure Boot and malformed Secure Boot variables.
- Use “installing” for package activity without numeric progress. Extracting binary packages previously produced a misleading “building from source” message.
- Add `--update --newuse` to package installation commands so packages installed earlier in the same run are skipped when they match. USE flag changes continue to trigger rebuilds.

## Reproduce the automated checks

```sh
cd gentoo-install
python3 -m unittest -v
```

## Limits

The regression suite checks configuration generation for all supported desktop managers. Real graphical boots were verified for LXDE and KDE. This does not establish that every desktop, repository, USE flag combination or physical device works. Source-built kernels and physical Wi-Fi hardware have not been tested in this run. The full KDE installation began before the repeated-package optimization was added; that optimization was verified separately with Portage and regression tests.

Bootloader and desktop configuration follow the [Gentoo Handbook](https://wiki.gentoo.org/wiki/Handbook:AMD64/Full/Installation) and [Gentoo LightDM documentation](https://wiki.gentoo.org/wiki/LightDM).
