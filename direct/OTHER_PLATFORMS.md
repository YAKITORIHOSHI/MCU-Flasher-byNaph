# Linux Mint and Fedora

These systems run the real application through their own adapters. Ubuntu's guide is
[UBUNTU.md](UBUNTU.md); [the verification record](../audit/PLATFORM_VERIFICATION.md) says
exactly what has been tested on each system. In short, compile and the workspace are
tested in hosted CI, and flashing a real board over USB has not been tested on these
systems yet. macOS is not supported.

| System | CPU | Entry in `LAUNCHER/` | Packages installed by |
| --- | --- | --- | --- |
| Linux Mint 22.x / 23.x | amd64 | `LINUX_MINT` | `apt-get`, using its Ubuntu 24.04 / 26.04 base names |
| Fedora 44 or newer | x86_64, aarch64 | `FEDORA`, `FEDORA_ARM64` | `dnf` |

Allow about 10 GB of free space, and 20 GB to be comfortable. At least four CPU cores
are required.

## Linux Mint

Mint uses the same setup as Ubuntu, with its Ubuntu 24.04 package names. It is admitted
only as 22.x on that base. LMDE is based on Debian rather than Ubuntu, so it is refused,
and so is Mint 23 until it has its own checks.

```bash
./LAUNCHER/LINUX_MINT            # or double-click it
./LAUNCHER/LINUX_MINT --check    # read-only diagnosis
./LAUNCHER/LINUX_MINT --repair   # rebuild the private runtime
```

To use a USB serial device, add your account to `dialout` and sign in again:
`sudo usermod -aG dialout "$USER"`. USB programmers may also need PlatformIO's udev rules.

## Fedora

Fedora never goes through Ubuntu's `apt-get` setup. Bootstrap reads the libraries and
tools that are missing, then runs `sudo dnf install` (or `pkexec` from a desktop) for only
those packages. To install them yourself, `--check` prints the exact command.

```bash
./LAUNCHER/FEDORA                # FEDORA_ARM64 on aarch64
./LAUNCHER/FEDORA --check
./LAUNCHER/FEDORA --repair
```

- **Atomic desktops** (Silverblue, Kinoite): `dnf` cannot change the system, so Bootstrap
  prints the `rpm-ostree install` command to run instead. Restart and launch again.
- **USB serial:** the same `dialout` step as Mint applies.
- **ARM64:** PyQt5 has no Linux ARM64 wheels, so the sample viewer uses Fedora's
  `python3-qt5` and `python3-qscintilla-qt5`.
