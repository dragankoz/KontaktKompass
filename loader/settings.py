"""Where things are on this PC. settings.json beside this file says it (see README.md); what it leaves out is looked for in the usual places."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ("kontakt", "default_multi", "kontakt_settings", "index", "livebridge", "work", "template", "presets")


class Settings:
    def __init__(self, values, local=None):
        wrong = [k for k in values if k not in KEYS]
        if wrong:
            raise ValueError("settings.json: unknown setting " + ", ".join(wrong))
        local = local or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        get = lambda k, usual="": os.path.expandvars(values.get(k) or usual)
        self.kontakt = get("kontakt") or installed()
        # a portable Kontakt keeps its data in UserData, beside its program folder
        portable = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(self.kontakt))), "UserData")
        data = portable if self.kontakt and os.path.isdir(portable) else os.path.join(local, "Native Instruments")
        self.default_multi = get("default_multi", os.path.join(data, "Kontakt 8", "default", "kontakt_def.nkm"))
        self.kontakt_settings = get("kontakt_settings", os.path.join(data, "Settings.cfg"))
        self.index = get("index", os.path.join(os.path.dirname(HERE), "bin", "publish", "kontakt-kompass.db"))
        self.livebridge = get("livebridge")
        self.work = get("work", os.path.join(local, "KontaktKompass", "loader"))
        self.template = get("template")
        self.presets = get("presets")


def installed():
    """Kontakt 8 as its installer registers it, else the usual folder"""
    folder = r"C:\Program Files\Native Instruments\Kontakt 8"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Native Instruments\Kontakt 8") as k:
            folder = winreg.QueryValueEx(k, "InstallDir")[0]
    except (ImportError, OSError):
        pass
    return os.path.join(folder, "Kontakt 8.exe")


def read(path=os.path.join(HERE, "settings.json")):
    if not os.path.exists(path):
        return Settings({})
    with open(path, encoding="utf-8-sig") as f:
        return Settings(json.load(f))
