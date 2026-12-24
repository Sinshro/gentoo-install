# Command-line and profile reference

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

The included [example.json](../example.json) is a partial profile for `/dev/vda`; [dual-boot.json](../dual-boot.json) demonstrates free-space mode with an existing EFI partition. Both paths are examples, not automatic disk detection. When using the single-file GitHub download, these examples are not downloaded; get them from the repository or generate `my.json` as above.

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
