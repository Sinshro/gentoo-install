import unittest
from unittest.mock import patch
import install as gi


class InstallerTests(unittest.TestCase):
    config = dict(gi.DEFAULTS, disk="/dev/vdb")

    def test_device_names(self):
        self.assertEqual(gi.partitions("/dev/nvme0n1", 0),
                         ("/dev/nvme0n1p1", "/dev/nvme0n1p2", None))
        self.assertEqual(gi.partitions("/dev/vdb", 1),
                         ("/dev/vdb1", "/dev/vdb2", "/dev/vdb3"))

    def test_profiles(self):
        gi.validate(self.config)
        gi.validate(dict(self.config, use="wifi -bluetooth", packages="app-editors/vim sys-apps/tree",
                         init="systemd", fs="btrfs", desktop="xfce"))
        for k, bad in [("use", "$(id)"), ("packages", "--unmerge"), ("user","root"),
                       ("jobs", True), ("disk","/dev/../etc"), ("swap",-1),
                       ("timezone","../etc"), ("init","other"), ("password","secret")]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                gi.validate(dict(self.config, **{k:bad}))

    def test_uefi_without_secure_boot_support(self):
        with patch("install.os.geteuid", return_value=0), \
                patch("install.Path.exists", return_value=True), \
                patch("install.Path.is_dir", return_value=True), \
                patch("install.Path.glob", return_value=[]), \
                patch("install.shutil.which", return_value="/bin/tool"), \
                patch("install.inspect_disk", return_value=({"size":32*gi.GIB}, "1")):
            self.assertEqual(gi.preflight(self.config), ({"size":32*gi.GIB}, "1"))
            with patch("install.Path.is_dir", return_value=False):
                with self.assertRaisesRegex(ValueError, "UEFI"):
                    gi.preflight(self.config)
            with gi.tempfile.TemporaryDirectory() as tmp:
                variable = gi.Path(tmp)/"SecureBoot"
                for value in (b"\x07\0\0\0\x01", b""):
                    variable.write_bytes(value)
                    with patch("install.Path.glob", return_value=[variable]):
                        with self.assertRaisesRegex(ValueError, "Secure Boot"):
                            gi.preflight(self.config)
                variable.write_bytes(b"\x07\0\0\0\0")
                with patch("install.Path.glob", return_value=[variable]):
                    gi.preflight(self.config)

    @patch("install.disks")
    def test_busy_targets(self, disks):
        base = dict(path="/dev/vdb", size=32*gi.GIB, type="disk", rm=False, ro=False, mountpoints=[])
        for change in [dict(type="part"), dict(ro=True), dict(rm=True), dict(size=gi.GIB),
                       dict(mountpoints=["/"]), dict(mountpoints=["[SWAP]"])]:
            disks.return_value = [dict(base, **change)]
            with self.assertRaises(ValueError):
                gi.inspect_disk("/dev/vdb", 2)

    @patch("install.run")
    @patch("install.inspect_disk", return_value=({}, "changed"))
    def test_device_replacement(self, inspect, run):
        with self.assertRaises(ValueError):
            gi.format_disk("/dev/vdb", 0, "ext4", ({}, "old"))
        run.assert_not_called()

    @patch("install.run")
    @patch("install.inspect_disk", return_value=({}, "same"))
    def test_erase_clears_previous_filesystem_signatures(self, inspect, run):
        gi.format_disk("/dev/vdb", 1, "btrfs", ({}, "same"))
        calls = [call.args for call in run.call_args_list]
        for device, formatter in (("/dev/vdb1", "mkfs.fat"),
                                  ("/dev/vdb2", "mkfs.btrfs"),
                                  ("/dev/vdb3", "mkswap")):
            wipe = calls.index(("wipefs", "--all", device))
            create = next(i for i, args in enumerate(calls) if args[0] == formatter)
            self.assertLess(wipe, create)

    def test_review_starts_install_after_displaying_plan(self):
        c=self.config.copy()
        with patch("install.choose",side_effect=["Accounts", "Review plan"]), \
             patch("install.user_menu",return_value="$y$dummy"), \
             patch("install.preflight",return_value=({"size":32*gi.GIB,"model":"","serial":""},"1")), \
             patch("install.read",return_value="vda 32G disk"), \
             patch("install.show",return_value=True) as show:
            hashed, target = gi.menu(c)
            self.assertEqual(hashed, "$y$dummy")
            self.assertEqual(target[1], "1")
        show.assert_called_once()
        self.assertIn("Delete all partitions and data",show.call_args.args[1])

    def test_install_rejects_replacement_after_menu_review(self):
        with patch("install.verify_settings", return_value=(({}, "new"), "stage")), \
             patch("install.prepare_storage") as prepare:
            with self.assertRaisesRegex(ValueError, "disk changed after review"):
                gi.install(self.config, "hash", ({}, "reviewed"))
        prepare.assert_not_called()

    def test_install_starts_without_typed_phrase(self):
        c=self.config.copy()
        with patch("install.verify_settings",return_value=(({"size":32*gi.GIB,"model":"","serial":""},"1"),"stage")), \
             patch("install.run"), patch("install.sys.stdin.isatty",return_value=True), \
             patch("install.sys.stdout.isatty",return_value=True), \
             patch("install.network_profiles",return_value={}), \
             patch("install.tempfile.mkdtemp",return_value="/tmp/gi-dummy"), \
             patch("install.Path.is_mount",return_value=False), patch("install.Path.rmdir"), \
             patch("install.prepare_storage") as prepare, patch("install.mount_target"), \
             patch("install.configure_mirror"), patch("install.retry_inside"), patch("install.packages"), \
             patch("install.configure"), patch("builtins.print"), patch("install.status"):
            gi.install(c,"$y$dummy")
        prepare.assert_called_once()

    def test_sections_cover_all_settings_once(self):
        keys = [key for group in gi.GROUPS.values() for key in group]
        self.assertCountEqual(keys, list(gi.DEFAULTS))

    def test_desktop_preserves_other_settings(self):
        for desktop, (label, _) in gi.DESKTOPS.items():
            before = dict(self.config, user="sam", ssh="yes", swap=0, fs="btrfs")
            after = before.copy()
            with patch("install.choose", return_value=label.split(" / ")[0]), patch("install.confirm", return_value=True):
                gi.edit(after, "desktop")
            gi.validate(after)
            self.assertEqual(after["desktop"], desktop)
            for key in set(before) - {"desktop"}:
                self.assertEqual(before[key], after[key])

    def test_profile_import(self):
        with gi.tempfile.TemporaryDirectory() as tmp:
            path = gi.Path(tmp)/"settings.json"
            path.write_text('{"user":"sam","init":"systemd"}')
            self.assertEqual(gi.profile(path), dict(gi.DEFAULTS, user="sam", init="systemd"))
            for invalid in ('{"password":"bad"}', '{"disk":null}', '{"swap":true}', '[]'):
                path.write_text(invalid)
                with self.assertRaises(ValueError):
                    gi.profile(path)

    @patch("install.sys.stdin.isatty", return_value=True)
    @patch("builtins.print")
    def test_retry_only_failed_command(self, *_):
        error = gi.sp.CalledProcessError(1, "emerge")
        with patch("install.inside", side_effect=[error, None]) as inside, \
                patch("builtins.input", return_value="retry"), patch("install.format_disk") as fmt:
            gi.retry_inside("/mnt/example", "emerge", "app-editors/nano")
            self.assertEqual(inside.call_count, 2)
            self.assertEqual(inside.call_args_list[0], inside.call_args_list[1])
            fmt.assert_not_called()

    @patch("builtins.print")
    def test_session_log_omits_password(self, _):
        with gi.tempfile.TemporaryDirectory() as tmp:
            folder = gi.Path(tmp)
            with patch("install.tempfile.mkdtemp", return_value=tmp), gi.session(self.config):
                gi.run("true", input="test-secret")
                gi.run("echo", "completed")
            self.assertIn("completed", (folder/"install.log").read_text())
            for file in folder.iterdir():
                self.assertNotIn("test-secret", file.read_text())

    @patch("install.read")
    @patch("install.Path.iterdir", return_value=[])
    def test_mounted_partition_blocks_whole_disk(self, _, read):
        disk = dict(path="/dev/vdb", type="disk", size=32*gi.GIB, rm=False, ro=False,
                    serial="scratch", mountpoints=[], children=[
                        dict(path="/dev/vdb1", type="part", mountpoints=["/mnt/live"])])
        read.return_value = gi.json.dumps({"blockdevices":[disk]})
        with self.assertRaisesRegex(ValueError, "mounted"):
            gi.inspect_disk("/dev/vdb", 0)
        self.assertIn("--tree", read.call_args.args)

    def test_ssh_off_masks_socket_generator_and_server(self):
        with gi.tempfile.TemporaryDirectory() as tmp:
            root = gi.Path(tmp)
            gi.disable_systemd_ssh(root)
            gi.disable_systemd_ssh(root)
            for name in ("system-generators/systemd-ssh-generator", "system/sshd.service",
                         "system/sshd.socket"):
                self.assertEqual(gi.os.readlink(root/"etc/systemd"/name), "/dev/null")

    def test_advanced_plan(self):
        free = dict(self.config, layout="free", root_gib=32, efi="/dev/vdb1")
        gi.validate(free)
        text = gi.plan(free)
        self.assertIn("Add EFI/Gentoo/grubx64.efi to /dev/vdb1", text)
        self.assertNotIn("Delete all", text)
        self.assertNotIn("Swap in GiB", text)
        self.assertIn("32 GiB", text)
        with self.assertRaises(ValueError):
            gi.validate(dict(free, layout="erase"))
        with self.assertRaises(ValueError):
            gi.validate(dict(free, layout="reuse"))

    def test_free_extent_limits(self):
        disk = {"path":"/dev/vdb", "log-sec":512}
        with patch("install.read", side_effect=["2048",str(2048+24*gi.GIB//512-1)]*2):
            self.assertEqual(gi.free_extent(disk, 16), (2048, 2047+16*gi.GIB//512))
            with self.assertRaises(ValueError):
                gi.free_extent(disk, 25)

    @patch("install.run")
    def test_boot_order_append(self, run):
        before = "BootOrder: 0007,0001\nBoot0001* A\nBoot0007* B"
        with patch("install.read", side_effect=[before, "1", before+"\nBoot0002* Gentoo"]):
            gi.register_boot(dict(self.config, efi="/dev/vdb1"))
        run.assert_called_with("efibootmgr", "--bootorder", "0007,0001,0002")

    def test_network_copy_opt_in(self):
        with self.assertRaises(ValueError):
            gi.validate(dict(self.config, copy_net="yes", network="dhcpcd"))
        with gi.tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            m = gi.Path(tmp)
            data = {"test.nmconnection":b"dummy"}
            gi.write_network(m, data)
            target = m/"etc/NetworkManager/system-connections/test.nmconnection"
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                gi.write_network(m, data)

    def test_desktop_choices(self):
        for desktop in ("hyprland", "kde", "i3", "gnome", "xfce"):
            gi.validate(dict(self.config,desktop=desktop))
            self.assertTrue(gi.DESKTOPS[desktop][1])

    def test_display_manager_packages_for_both_init_systems(self):
        for init in ("openrc", "systemd"):
            for desktop, manager in gi.MANAGERS.items():
                with self.subTest(init=init, desktop=desktop), gi.tempfile.TemporaryDirectory() as tmp:
                    m = gi.Path(tmp)
                    (m/"etc/portage").mkdir(parents=True)
                    calls = []
                    gi.desktop_packages(m, dict(self.config, init=init, desktop=desktop),
                                        lambda *atoms: calls.extend(atoms))
                    self.assertIn("sys-apps/dbus", calls)
                    self.assertEqual("gui-libs/display-manager-init" in calls, init == "openrc")
                    self.assertEqual("sys-auth/elogind" in calls, init == "openrc")
                    if manager == "lightdm":
                        for atom in ("x11-misc/lightdm", "x11-misc/lightdm-gtk-greeter",
                                     "x11-base/xorg-server", "x11-apps/xinit"):
                            self.assertIn(atom, calls)

    def test_desktops_enable_login_manager_and_session(self):
        for init in ("openrc", "systemd"):
            for desktop, manager in gi.MANAGERS.items():
                with self.subTest(init=init, desktop=desktop), gi.tempfile.TemporaryDirectory() as tmp:
                    m = gi.Path(tmp)
                    (m/"etc/conf.d").mkdir(parents=True)
                    sessions = m/"usr/share/xsessions"
                    sessions.mkdir(parents=True)
                    (sessions/(desktop.upper()+".desktop")).touch()
                    c = dict(self.config, init=init, desktop=desktop)
                    with patch("install.inside") as inside:
                        gi.configure_desktop(m, c)
                    if init == "openrc":
                        inside.assert_any_call(m, "rc-update", "add", "display-manager", "default")
                        inside.assert_any_call(m, "rc-update", "add", "dbus", "default")
                        inside.assert_any_call(m, "rc-update", "add", "elogind", "default")
                        self.assertIn(manager, (m/"etc/conf.d/display-manager").read_text())
                    else:
                        inside.assert_any_call(m, "systemctl", "enable", manager+".service")
                        inside.assert_any_call(m, "systemctl", "set-default", "graphical.target")
                    if manager == "lightdm":
                        text = (m/"etc/lightdm/lightdm.conf.d/90-gentoo-guided.conf").read_text()
                        self.assertIn("greeter-session=lightdm-gtk-greeter", text)
                        self.assertIn("user-session="+desktop.upper(), text)
                        self.assertNotIn("autologin", text)

    def test_missing_desktop_session_stops_configuration(self):
        with gi.tempfile.TemporaryDirectory() as tmp, patch("install.inside") as inside:
            with self.assertRaisesRegex(ValueError, "No lxde login session"):
                gi.configure_desktop(gi.Path(tmp), dict(self.config, desktop="lxde"))
            inside.assert_not_called()

    def test_individual_settings_and_repos(self):
        c = self.config.copy()
        answers = dict(keymap="uk", timezone="Asia/Amman", mirror="middle-east",
                       init="systemd", bootloader="systemd-boot", kernel="gentoo-kernel",
                       audio="pipewire", ntp="timesyncd", repos="guru science", tools="yes")
        with patch("install.settings_choice", side_effect=lambda _, k: answers[k]):
            for key in answers:
                gi.edit(c, key)
        self.assertEqual(c, self.config | answers)
        self.assertIn("Amman", gi.ZONES["Asia"].split())
        self.assertEqual(gi.overlays(c), ["guru", "science"])
        self.assertEqual(gi.overlays(dict(c,desktop="hyprland")), ["guru","science","hyproverlay"])
        with patch("install.settings_choice", return_value=None):
            for key in answers:
                gi.edit(c, key)
        self.assertEqual(c, self.config | answers)

    def test_incompatible_settings(self):
        for fields in [dict(ntp="timesyncd"),dict(bootloader="systemd-boot"),
                       dict(bootloader="systemd-boot",init="systemd",layout="free"),
                       dict(bootloader="systemd-boot",init="systemd",efi_mib=512),
                       dict(repos="guru guru"),dict(repos="--help"),dict(repos="not-listed"),
                       dict(audio="other"),dict(mirror="https://example.org")]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                gi.validate(self.config | fields)

    def test_portage_options(self):
        with gi.tempfile.TemporaryDirectory() as tmp:
            m=gi.Path(tmp)
            p=m/"etc/portage"
            (p/"package.use").mkdir(parents=True)
            c=dict(self.config, tuning="native", buildpkg="yes", audio="pipewire", mirror="europe")
            gi.configure_mirror(m,c)
            gi.configure_portage(m,c)
            text=(p/"make.conf").read_text()
            for item in ["-march=native", "buildpkg", gi.MIRRORS["europe"], "distfiles.gentoo.org"]:
                self.assertIn(item,text)
            self.assertIn("sound-server pipewire-alsa",(p/"package.use/guided").read_text())
            with patch("install.read",return_value="*/* CPU_FLAGS_X86: mmx sse2"):
                gi.cpu_flags(m,lambda *args: None)
            self.assertEqual((p/"package.use/00cpu-flags").read_text().strip(),
                             "*/* CPU_FLAGS_X86: mmx sse2")

    def test_package_installation_skips_matching_packages_and_respects_use_changes(self):
        for binary in ("prefer", "source"):
            with self.subTest(binary=binary), patch("install.configure_portage"), \
                    patch("install.retry_inside") as emerge, patch("install.status"), \
                    patch("install.watch_builds", side_effect=lambda _: gi.contextlib.nullcontext()):
                gi.packages(gi.Path("/mnt/test"), dict(self.config, binary=binary))
                self.assertEqual(emerge.call_count, 2)
                for call in emerge.call_args_list:
                    args = call.args
                    self.assertIn("--update", args)
                    self.assertIn("--newuse", args)
                    self.assertEqual("--getbinpkg" in args, binary == "prefer")
                    self.assertNotIn("--binpkg-respect-use=n", args)

    @patch("install.inside")
    def test_time_service_choice(self, inside):
        with gi.tempfile.TemporaryDirectory() as tmp:
            m=gi.Path(tmp)
            gi.configure_time_audio(m,self.config)
            inside.assert_called_once_with(m,"rc-update","add","chronyd","default")
            inside.reset_mock()
            gi.configure_time_audio(m,dict(self.config,init="systemd",ntp="timesyncd"))
            inside.assert_called_once_with(m,"systemctl","enable","systemd-timesyncd.service")

    def test_account_passwords_and_ssh_services(self):
        for init in ("openrc", "systemd"):
            for root_mode in ("locked", "separate"):
                for ssh in ("no", "yes"):
                    with self.subTest(init=init, root_mode=root_mode, ssh=ssh), \
                            gi.tempfile.TemporaryDirectory() as tmp:
                        m = gi.Path(tmp)
                        for directory in ("etc/conf.d", "etc/env.d"):
                            (m/directory).mkdir(parents=True)
                        c = dict(self.config, init=init, root_mode=root_mode, ssh=ssh)
                        hashed = ("user-hash", "root-hash") if root_mode == "separate" else "user-hash"
                        with patch("install.inside") as inside, patch("install.bootloader"), \
                                patch("install.configure_desktop"), patch("install.configure_time_audio"):
                            gi.configure(m, c, hashed)
                        inside.assert_any_call(m, "chpasswd", "-e", input="user:user-hash\n")
                        if root_mode == "separate":
                            inside.assert_any_call(m, "chpasswd", "-e", input="root:root-hash\n")
                        else:
                            inside.assert_any_call(m, "passwd", "-l", "root")
                        self.assertEqual((m/"etc/sudoers.d/10-wheel").stat().st_mode & 0o777, 0o440)
                        if init == "openrc" and ssh == "yes":
                            inside.assert_any_call(m, "rc-update", "add", "sshd", "default")
                        if init == "systemd" and ssh == "no":
                            self.assertEqual(gi.os.readlink(m/"etc/systemd/system/sshd.service"), "/dev/null")

    def test_all_time_and_audio_service_settings(self):
        for init, ntps in (("openrc", ("chrony", "off")),
                           ("systemd", ("chrony", "off", "timesyncd"))):
            for ntp in ntps:
                for audio in gi.AUDIO:
                    with self.subTest(init=init, ntp=ntp, audio=audio), \
                            gi.tempfile.TemporaryDirectory() as tmp:
                        m = gi.Path(tmp)
                        (m/"etc/init.d").mkdir(parents=True)
                        (m/"etc/init.d/alsasound").touch()
                        with patch("install.inside") as inside:
                            gi.configure_time_audio(m, dict(self.config, init=init, ntp=ntp, audio=audio))
                        calls = [call.args[1:] for call in inside.call_args_list]
                        if init == "systemd":
                            enabled = [args[-1] for args in calls if args[:2] == ("systemctl", "enable")]
                            expected = [] if ntp == "off" else ["chronyd.service" if ntp == "chrony" else "systemd-timesyncd.service"]
                            self.assertEqual(enabled, expected)
                            self.assertEqual(any("--global" in args for args in calls), audio == "pipewire")
                        else:
                            self.assertEqual(("rc-update", "add", "chronyd", "default") in calls, ntp == "chrony")
                            self.assertEqual(("rc-update", "add", "alsasound", "boot") in calls, audio == "alsa")

    def test_bootloader_entry_validation(self):
        with gi.tempfile.TemporaryDirectory() as tmp:
            m=gi.Path(tmp)
            for d in ["etc","efi/EFI/BOOT","efi/loader/entries"]:
                (m/d).mkdir(parents=True)
            (m/"etc/fstab").write_text("UUID=xyz / ext4 defaults 0 1")
            (m/"efi/EFI/BOOT/BOOTX64.EFI").touch()
            (m/"efi/loader/entries/test.conf").write_text(
                "options root=UUID=xyz rw\nlinux /kernel\ninitrd /initrd\n")
            (m/"efi/kernel").touch()
            with self.assertRaises(ValueError):
                gi.check_systemd_boot(m)
            (m/"efi/initrd").touch()
            gi.check_systemd_boot(m)
            self.assertIn("timeout",(m/"efi/loader/loader.conf").read_text())

    def test_keyboard_search(self):
        rows = [("us", "English (US)"), ("uk", "English (UK)"), ("fr", "French AZERTY")]
        self.assertEqual(gi.search_row(rows, "fReN", 0), 2)
        self.assertEqual(gi.search_row(rows, "UK", 2), 1)
        self.assertEqual(gi.search_row(rows, "english", 1), 0)
        self.assertEqual(gi.search_row(rows, "english", 0, -1), 1)
        self.assertIsNone(gi.search_row(rows, "missing", 0))

    def test_normal_launch_opens_list(self):
        with patch("sys.argv", ["install.py"]), patch("install.choose", return_value=None) as choose:
            with self.assertRaises(SystemExit):
                gi.main()
        choose.assert_called_once()
        self.assertEqual(choose.call_args.args[0], "Installation")
        self.assertTrue(set(gi.GROUPS) <= dict(choose.call_args.args[2]).keys())

    def test_top_level_shortcuts(self):
        c = self.config.copy()
        with patch("install.choose", side_effect=["Keyboard & region", "keymap", None, "Portage", "mirror", None, None]) as picker, \
             patch("install.edit") as edit, self.assertRaises(SystemExit):
            gi.menu(c)
        rows, focus = picker.call_args_list[0].args[2:4]
        self.assertEqual([row[0] for row in rows[:2]], ["Storage", "Accounts"])
        self.assertEqual(focus, "Storage")
        self.assertEqual([call.args[1] for call in edit.call_args_list], ["keymap","mirror"])
        self.assertIn("bootloader", gi.GROUPS["System & boot"])

    def test_storage_confirm_returns_to_main_without_writes(self):
        for layout in ("erase", "free"):
            c = self.config.copy()
            disk = dict(path="/dev/vdb", type="disk", rm=False, ro=False, pttype="gpt", **{"log-sec":512})
            with patch("install.disks", return_value=[disk]), \
                    patch("install.inspect_disk", return_value=(disk, "1")), \
                    patch("install.free_extent", return_value=(2048, 80000000)), \
                    patch("install.describe", return_value="Test disk"), patch("install.read", return_value=""), \
                    patch("install.confirm", return_value=True), \
                    patch("install.choose", side_effect=["Storage", "/dev/vdb", layout, "Confirm", None]) as picker, \
                    patch("install.prepare_storage") as write, self.assertRaises(SystemExit):
                gi.menu(c)
            self.assertEqual(picker.call_args_list[1].args[0], "Target disk")
            self.assertEqual(picker.call_args_list[2].args[0], "Storage mode")
            self.assertEqual(c["disk"], "/dev/vdb")
            self.assertEqual(picker.call_args_list[3].args[2][-1][0], "Confirm")
            self.assertEqual(picker.call_args.args[0], "Installation")
            self.assertEqual(picker.call_args.args[3], "Storage")
            self.assertEqual(c["layout"], layout)
            write.assert_not_called()

    @patch("install.run")
    def test_short_password_and_mismatch(self, run):
        run.return_value.stdout = "$y$example\n"
        self.assertEqual(gi.password_hash("x","x"), "$y$example")
        for pair in [("", ""), ("a","b"), ("a\nb","a\nb")]:
            with self.assertRaises(ValueError):
                gi.password_hash(*pair)
        run.assert_called_once()

    def test_user_creation_keeps_hash_out_of_profile(self):
        c = self.config.copy()
        with patch("install.choose", side_effect=["Username","Password","Confirm"]), \
                patch("install.dialog", side_effect=["sam","x","x"]), \
                patch("install.password_hash", return_value="$y$dummy"):
            self.assertEqual(gi.user_menu(c,None), "$y$dummy")
        self.assertEqual(c, self.config | {"user":"sam"})
        with patch("install.choose", side_effect=["Username",None]), \
                patch("install.dialog",return_value="alice"):
            self.assertEqual(gi.user_menu(c, "$y$dummy"), "$y$dummy")
        self.assertEqual(c["user"], "sam")
