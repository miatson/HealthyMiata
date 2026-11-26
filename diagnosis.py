"""
diagnosis.py - turns all the check results into a short, ordered to-do list.

Each problem becomes a step with a priority (1 = do this first). Related problems
are merged into one step - for example "your PC keeps freezing" + "your BIOS is
old" becomes a single "Update your BIOS" step - so the list stays short and the
first step is always the most useful thing to do.

build_diagnosis(results) returns a list of (title, why) tuples, most important first.
"""

from checks import BAD, OK, WARN
from i18n import t

MAX_STEPS = 6


def build_diagnosis(results):
    found = {r.key: r for r in results if r.status in (BAD, WARN)}

    def has(key):
        return key in found

    def extra(key, name, default=None):
        return found[key].extra.get(name, default) if key in found else default

    steps = []          # (priority, title, why)

    # --- 1: protect your data and your PC
    if has("t_disk_health"):
        steps.append((1, t("dx_backup"), t("dx_backup_why")))
    elif has("t_disk_errors") and found["t_disk_errors"].status == BAD:
        steps.append((2, t("dx_backup"), t("dx_disk_errors_why")))
    if extra("t_security", "problem") == "no_av":
        steps.append((1, t("dx_antivirus"), t("dx_antivirus_why")))

    # --- 2: a device spamming errors (often the real cause of stutters and "GPU hangs")
    device_active = has("t_device_errors") and not extra("t_device_errors", "quiet", True)
    if device_active:
        steps.append((2, t("dx_device"), t("dx_device_why", source=extra("t_device_errors", "source", ""))))

    # --- 3: things that make the PC unstable
    if has("t_problem_devices"):
        steps.append((3, t("dx_broken_device", name=extra("t_problem_devices", "name", "")),
                      t("dx_broken_device_why")))
    if has("t_hardware"):
        steps.append((3, t("dx_overclock"), t("dx_overclock_why")))
    bios_old = extra("t_bios", "bios_old", False)
    if has("t_restarts"):
        count = extra("t_restarts", "count", 0)
        if bios_old:
            steps.append((3, t("dx_bios_freezes", board=extra("t_bios", "board", "")),
                          t("dx_bios_freezes_why", count=count)))
        else:
            steps.append((3, t("dx_freezes"), t("dx_freezes_why", count=count)))
    if extra("t_security", "problem") == "firewall":
        steps.append((4, t("dx_firewall"), t("dx_firewall_why")))

    # --- 4: crashes and graphics problems
    if has("t_bsod"):
        steps.append((4, t("dx_drivers"), t("dx_drivers_why")))
    if has("t_gpu") and not extra("t_gpu", "quiet", True):
        why = t("dx_gpu_after_device") if device_active else t("dx_gpu_why")
        steps.append((5, t("dx_gpu", software=extra("t_gpu", "software", "")), why))

    # --- 5: keeping Windows and drivers current
    if extra("t_security", "problem") == "old_defs":
        steps.append((5, t("dx_av_update"), t("dx_av_update_why")))
    if extra("t_update", "problem") == "pending":
        steps.append((5, t("dx_restart_updates"), t("dx_restart_updates_why")))
    elif extra("t_update", "problem") == "old":
        steps.append((5, t("dx_install_updates"), t("dx_install_updates_why")))
    if bios_old and not has("t_restarts"):          # already covered by the freezes step otherwise
        steps.append((6, t("dx_bios"), t("dx_bios_why")))
    if extra("t_bios", "gpu_old", False):
        steps.append((6, t("dx_gpu_driver"), t("dx_gpu_driver_why")))

    # --- 6: comfort and speed
    if has("t_storage"):
        steps.append((7, t("dx_space", letter=extra("t_storage", "letter", "C")), t("dx_space_why")))
    if has("t_memory"):
        steps.append((8, t("dx_memory"), t("dx_memory_why")))
    if has("t_crashes"):
        steps.append((8, t("dx_app", app=extra("t_crashes", "app", "")), t("dx_app_why")))
    if has("t_startup"):
        steps.append((9, t("dx_startup"), t("dx_startup_why")))
    if has("t_uptime"):
        steps.append((9, t("dx_restart"), t("dx_restart_why")))

    steps.sort(key=lambda step: step[0])           # stable sort: same priority keeps the order above
    return [(title, why) for _, title, why in steps]


def split_steps(steps):
    """The steps to show, and how many more there are."""
    return steps[:MAX_STEPS], max(0, len(steps) - MAX_STEPS)
