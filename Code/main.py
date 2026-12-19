"""Forex Insight entry point.

First run: the brand splash, the onboarding wizard, then the taskbar widget.
`--setup` (relaunch from a running widget): the wizard without the splash.
Every later run: the brand splash, then the taskbar widget.
"""

import ctypes
import sys
import time

from common import (APP_ID, load_config, migrate_from_old_name, set_dpi_aware,
                    single_instance)


def main():
    set_dpi_aware()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass

    want_setup = "--setup" in sys.argv
    # --setup is launched by a running widget that is just exiting; give it a moment.
    for _ in range(20 if want_setup else 1):
        if single_instance():
            break
        time.sleep(0.25)
    else:
        return

    migrate_from_old_name()
    if not want_setup:
        import splash
        splash.show()

    if want_setup or not load_config()["onboarded"]:
        from onboarding import Onboarding
        if not Onboarding().run():
            return

    from widget import TaskbarWidget
    TaskbarWidget().run()


if __name__ == "__main__":
    main()
