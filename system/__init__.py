"""
system - everything that differs between Windows, macOS and Linux.

The rest of Ghost calls `system.something()` and never asks which computer it is on.
windows.py, mac.py and linux.py each provide the same names:

  Facts       OS, CHORD, DICTATION, LAUNCHER, APP_EXAMPLE, ADMIN_NOTE, APPS, SENSITIVE,
              SHORTCUTS, SWITCH, PEN_KEY, SHELL, QUIET, CATCH_ALPHA, SPANS_MONITORS, font(), scale(), cannot_control()
  Screens     virtual_screen(), monitors(), work_bottom(), grab(), read_text()
  Windows     foreground(), focus(), window_at(), window_pid(), window_exe(), window_rect(),
              is_desktop(), fills(), window_action(), show_desktop(), windows(), raise_window(), place_window()
  Input       cursor(), set_cursor(), pin(), unpin(), button(), wheel(), key(), char(),
              needs_shift(), risky_shortcut(), media(), button_down()
  Devices     voices(), synthesize(), printers(), print_file(), devices(), blender(),
              connected(), device_folders(), network(), network_name(), scan()
  Apps        installed_apps(), launch(), pictures_folder(), user_folders(), open_path(), shell_command(), settings_folder()
  Overlay     prepare(), Hotkeys, make_ink(), float_window(), fade_window(), style_window(), give_keyboard(), make_glass(), tend(), Surface

Positions are in the units the mouse uses: pixels, or points on a Mac.
"""

import sys

if sys.platform == "win32":
    from .windows import *  # noqa: F401,F403
elif sys.platform == "darwin":
    from .mac import *  # noqa: F401,F403
else:
    from .linux import *  # noqa: F401,F403
