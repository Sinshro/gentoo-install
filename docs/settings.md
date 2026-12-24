# Installer settings

## Settings

- **Keyboard and time zone** choose the installed Linux console keymap and a region and city. The live console, SSH client and graphical keyboard layouts are unchanged. Custom accepts an IANA time zone.
- **Mirror** sets GENTOO_MIRRORS for Portage with the [Gentoo CDN](https://distfiles.gentoo.org/) as fallback. The signed stage and binary package host remain unchanged. Regional endpoints come from the [Gentoo mirror list](https://api.gentoo.org/mirrors/distfiles.xml).
- **Bootloader** defaults to GRUB. This installer supports systemd-boot on systemd with `erase` storage mode and an ESP of at least 1024 MiB. It uses bootctl, dracut and kernel-install, then checks the boot entry and its referenced kernel and initramfs. Shared EFI partitions use GRUB.
- **Audio** can follow the desktop profile, install PipeWire with WirePlumber, install PulseAudio or add ALSA utilities. Desktop dependencies can bring in a sound server even with ALSA selected. On OpenRC, use gentoo-pipewire-launcher for sessions without XDG autostart. The generated i3 session starts it automatically.
- **NTP** defaults to Chrony. Choose systemd-timesyncd on systemd, or turn network time off.
- **Additional repositories** is a multi-select list. Enter toggles an entry. Select Done to accept. Only enable repositories you trust. Use a space-separated list of names in the JSON repos field. Repositories sync through eselect-repository and emaint. Enabling a repository does not globally accept unstable packages. Hyprland enables testing keywords for hyproverlay only.
- **Portage** also offers native compiler tuning, CPU_FLAGS_X86 detection via cpuid2cpuflags, local package retention via FEATURES=buildpkg and a toolkit with gentoolkit, portage-utils and genlop. These are opt-in. Native builds and CPU flags use the processor visible to the LiveCD. Leave them off for portable images. Buildpkg consumes additional disk space.
