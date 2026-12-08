# -*- coding: utf-8 -*-
"""
Зависимости (опционально):
    pip install psutil pystray Pillow
Сборка:
    pyinstaller --onefile --noconsole --noupx --name MotherBoardInfoPro main.py
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import subprocess, sys, threading, os, time, shutil, tempfile, webbrowser
import math, random
from datetime import datetime
import subprocess
import sys
import os


try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

try:
    from PIL import Image, ImageDraw
    import pystray
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

try:
    import winsound
    HAS_SOUND = True
except ImportError:
    HAS_SOUND = False

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PS_EXE = shutil.which("pwsh") or "powershell"
APP_TITLE = "MotherBoard Info Pro"
APP_VERSION = "1.3"
SOUND_ON = True          # звук «блип» при нажатии кнопок (только Windows)

# ---------- Палитры ----------
THEMES = {
    "cs16": dict(                      # классический CS 1.6: оливковый + янтарный HUD
        bg="#3e4637", panel="#1d2218", panel2="#4c5844",
        fg="#d9dfd0", muted="#8c9684",
        accent="#ffa000", accent2="#ffd060", sel="#5a6b48",
        ok="#5ee04a", hot="#e03a2e",
        edge_hi="#7a8670", edge_lo="#232819"),
    "cs2": dict(                       # CS2: графит + оранжево-жёлтый
        bg="#161a20", panel="#0d1014", panel2="#232a33",
        fg="#dfe6ee", muted="#7f8b99",
        accent="#f0a020", accent2="#ffd27a", sel="#2f4a6b",
        ok="#5ad16a", hot="#ff5a4d",
        edge_hi="#3a4552", edge_lo="#07090c"),
}

BOOT_LINES = [
    "] MotherBoard Info Pro v%s :: build CS-1.6" % APP_VERSION,
    "] Initializing WMI subsystem ............. OK",
    "] Loading PowerShell core ................ OK",
    "] Scanning PCI bus ....................... OK",
    "] Mounting hardware.dll .................. OK",
    "] Connecting to 127.0.0.1:27015 .......... OK",
    "] Bomb has been planted... just kidding.",
    "] Fire in the hole!",
    "] Ready.",
]

SCRAMBLE_CHARS = "01#$%&@?!<>/\\|=+*"


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    ra = tuple(int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    rb = tuple(int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(ra, rb))


# ============================================================
#  POWERSHELL
# ============================================================

def _decode(b: bytes) -> str:
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            s = b.decode(enc)
            if "\ufffd" not in s:
                return s
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


def run_ps(cmd: str, timeout: int = 120) -> str:
    prelude = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
               "$OutputEncoding=[System.Text.Encoding]::UTF8;")
    try:
        r = subprocess.run(
            [PS_EXE, "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", prelude + cmd],
            capture_output=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return _decode(r.stdout).strip() or _decode(r.stderr).strip()
    except Exception as e:
        return f"Ошибка: {e}"


PS_MB = r'''
$ErrorActionPreference='SilentlyContinue'
$mb   = Get-CimInstance Win32_BaseBoard
$bios = Get-CimInstance Win32_BIOS
"=== МАТЕРИНСКАЯ ПЛАТА ==="
"Производитель : $($mb.Manufacturer)"
"Модель        : $($mb.Product)"
"Версия        : $($mb.Version)"
"Серийный №    : $($mb.SerialNumber)"
""
"Возможный чипсет:"
Get-CimInstance Win32_PnPEntity | Where-Object {
    $_.Name -match 'LPC|ISA Bridge|Host Bridge|PCI Express Root Complex'
} | Select-Object -First 6 | ForEach-Object { "   - $($_.Name)" }
""
"=== BIOS / UEFI ==="
"Производитель : $($bios.Manufacturer)"
"Версия        : $($bios.SMBIOSBIOSVersion)"
"Дата          : $($bios.ReleaseDate)"
'''

PS_CPU = r'''
$c = Get-CimInstance Win32_Processor | Select-Object -First 1
"=== ПРОЦЕССОР ==="
"Модель        : $($c.Name)"
"Производитель : $($c.Manufacturer)"
"Ядер         : $($c.NumberOfCores)"
"Потоков       : $($c.NumberOfLogicalProcessors)"
"Базовая МГц   : $($c.MaxClockSpeed)"
"Кэш L2/L3     : $($c.L2CacheSize) KB / $($c.L3CacheSize) KB"
"Сокет         : $($c.SocketDesignation)"
'''

PS_RAM = r'''
$m = Get-CimInstance Win32_PhysicalMemory
$sum = ($m | Measure-Object Capacity -Sum).Sum
"=== ОПЕРАТИВНАЯ ПАМЯТЬ ==="
"Всего: $([math]::Round($sum/1GB,2)) GB"
""
$i = 0
$m | ForEach-Object {
   $i++
   "Слот $i ($($_.DeviceLocator)): $([math]::Round($_.Capacity/1GB,0)) GB  " +
   "$($_.Speed) MHz  $($_.Manufacturer)  $($_.PartNumber)"
}
""
$arr = Get-CimInstance Win32_PhysicalMemoryArray
"Слотов всего : $($arr.MemoryDevices)"
'''

PS_GPU = r'''
Get-CimInstance Win32_VideoController | ForEach-Object {
   "=== $($_.Name) ==="
   "VRAM         : $([math]::Round($_.AdapterRAM/1MB,0)) MB"
   "Драйвер      : $($_.DriverVersion)"
   "Дата драйвера: $($_.DriverDate)"
   "Разрешение   : $($_.CurrentHorizontalResolution) x $($_.CurrentVerticalResolution) @ $($_.CurrentRefreshRate) Hz"
   "Видеопроцессор: $($_.VideoProcessor)"
   ""
}
'''

PS_DISKS = r'''
"=== ФИЗИЧЕСКИЕ ДИСКИ ==="
Get-PhysicalDisk | ForEach-Object {
   "$($_.FriendlyName)  |  $($_.MediaType)  |  $($_.BusType)  |  $([math]::Round($_.Size/1GB,0)) GB  |  $($_.HealthStatus)"
}
""
"=== ЛОГИЧЕСКИЕ ДИСКИ ==="
Get-Volume | Where-Object DriveLetter | Sort-Object DriveLetter | ForEach-Object {
   "$($_.DriveLetter):  $($_.FileSystem)  $([math]::Round(($_.Size-$_.SizeRemaining)/1GB,1))/$([math]::Round($_.Size/1GB,1)) GB  $($_.FileSystemLabel)"
}
'''

PS_NET = r'''
"=== СЕТЕВЫЕ АДАПТЕРЫ (АКТИВНЫЕ) ==="
Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object {
   $ip = (Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -EA SilentlyContinue).IPAddress
   "$($_.Name)  [$($_.Status)]"
   "   Адаптер : $($_.InterfaceDescription)"
   "   Скорость: $($_.LinkSpeed)"
   "   MAC     : $($_.MacAddress)"
   "   IPv4    : $ip"
   ""
}
"=== ВСЕ АДАПТЕРЫ ==="
Get-NetAdapter | ForEach-Object {
   " - $($_.Name)  [$($_.Status)]  $($_.InterfaceDescription)"
}
'''

PS_PCI = r'''
Get-CimInstance Win32_PnPEntity | Where-Object PNPClass | Sort-Object PNPClass, Name | ForEach-Object {
   "[$($_.PNPClass)] $($_.Name)"
}
'''

PS_DRIVERS = r'''
$bad = Get-PnpDevice | Where-Object { $_.Status -ne 'OK' -and $_.Status -ne 'Unknown' -and $_.Status -ne 'Disabled' }
if ($bad) {
   "=== УСТРОЙСТВА С ПРОБЛЕМАМИ ==="
   $bad | ForEach-Object {
      " [$($_.Status)]  $($_.Class)  —  $($_.FriendlyName)"
   }
} else {
   "Все драйверы в порядке. Устройств с ошибками не найдено."
}
""
"=== УСТРОЙСТВА БЕЗ ДРАЙВЕРОВ ==="
$noDrv = Get-CimInstance Win32_PnPEntity | Where-Object {
    $_.ConfigManagerErrorCode -eq 28
}
if ($noDrv) {
   $noDrv | ForEach-Object { " ! $($_.Name)" }
} else { "Нет устройств без драйверов." }
'''

PS_USB = r'''
"=== USB КОНТРОЛЛЕРЫ ==="
Get-CimInstance Win32_USBController | ForEach-Object { " - $($_.Name)" }
""
"=== USB ХАБЫ ==="
Get-CimInstance Win32_USBHub | Sort-Object DeviceID | ForEach-Object {
    " - $($_.Name)   [$($_.Status)]"
}
""
"=== ПОДКЛЮЧЁННЫЕ USB-УСТРОЙСТВА ==="
Get-PnpDevice -Class USB -Status OK | Sort-Object FriendlyName | ForEach-Object {
    " - $($_.FriendlyName)"
}
'''

PS_TEST = r'''
$ctrl = @(Get-CimInstance Win32_USBController)
"Контроллеров USB: $($ctrl.Count)"
$bad = $ctrl | Where-Object { $_.Status -and $_.Status -ne 'OK' }
if ($bad) { $bad | ForEach-Object { " ! КОНТРОЛЛЕР: $($_.Name) [$($_.Status)]" } }
else      { " Все контроллеры в норме." }
""
$hubs = @(Get-CimInstance Win32_USBHub)
$badH = $hubs | Where-Object { $_.Status -and $_.Status -ne 'OK' }
if ($badH) { $badH | ForEach-Object { " ! ХАБ: $($_.Name) [$($_.Status)]" } }
else       { " Все хабы в норме." }
""
$devErr = @(Get-PnpDevice -Class USB | Where-Object { $_.Status -ne 'OK' })
if ($devErr.Count -gt 0) {
   $devErr | ForEach-Object { " ! $($_.FriendlyName)  [$($_.Status)]" }
} else {
   " Устройств USB с ошибками нет."
}
'''

PS_SUMMARY = r'''
$cs   = Get-CimInstance Win32_ComputerSystem
$cpu  = Get-CimInstance Win32_Processor | Select-Object -First 1
$os   = Get-CimInstance Win32_OperatingSystem
$mb   = Get-CimInstance Win32_BaseBoard
$ram  = (Get-CimInstance Win32_PhysicalMemory | Measure-Object Capacity -Sum).Sum
"$($cs.Manufacturer)|$($cs.Model)"
"$($cpu.Name)"
"$([math]::Round($ram/1GB,1)) GB"
"$($os.Caption) $($os.Version) (build $($os.BuildNumber))"
"$($mb.Manufacturer) $($mb.Product)"
'''


# ============================================================
#  ВИДЖЕТЫ В СТИЛЕ CS
# ============================================================

class CSButton(tk.Label):
    """Плоская кнопка в духе меню CS 1.6: рамка, подсветка текста при наведении."""

    def __init__(self, master, app, text, command):
        super().__init__(master, text=text, font=("Tahoma", 9, "bold"),
                         padx=14, pady=6, cursor="hand2", bd=0,
                         highlightthickness=1)
        self.app, self.command = app, command
        self._t, self._target, self._job, self._pressed = 0.0, 0.0, None, False
        self.bind("<Enter>", lambda e: self._go(1.0))
        self.bind("<Leave>", lambda e: (self._unpress(), self._go(0.0)))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._click)
        self._paint()

    def recolor(self):
        self._paint()

    def _paint(self):
        P = self.app.P
        if self._pressed:
            self.config(bg=P["panel"], fg=P["accent"],
                        highlightbackground=P["accent"])
        else:
            self.config(bg=mix(P["panel2"], P["sel"], self._t),
                        fg=mix(P["fg"], P["accent2"], self._t),
                        highlightbackground=mix(P["edge_lo"], P["accent"], self._t))

    def _go(self, target):
        self._target = target
        if self._job is None:
            self._step()

    def _step(self):
        d = self._target - self._t
        if abs(d) < 0.03:
            self._t, self._job = self._target, None
            self._paint()
            return
        self._t += d * 0.35
        self._paint()
        self._job = self.after(16, self._step)

    def _press(self, _e):
        self._pressed = True
        self._paint()

    def _unpress(self):
        if self._pressed:
            self._pressed = False
            self._paint()

    def _click(self, e):
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        self._unpress()
        if inside and self.command:
            if HAS_SOUND and SOUND_ON:
                threading.Thread(target=lambda: winsound.Beep(1100, 25),
                                 daemon=True).start()
            self.command()


class SegBar(tk.Canvas):
    """HUD-полоса из сегментов (как здоровье/броня в CS). Мигает последний сегмент."""
    N = 28

    def __init__(self, master, app):
        super().__init__(master, height=24, highlightthickness=0, bd=0)
        self.app = app
        self.cur = self.target = 0.0
        self.n = 0
        self.items = []
        self.bind("<Configure>", self._rebuild)
        self._loop()

    def set(self, v):
        self.target = max(0.0, min(100.0, float(v)))

    def _rebuild(self, _e=None):
        self.delete("all")
        self.items = []
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        gap = 3
        sw = (w - gap * (self.N - 1)) / self.N
        for i in range(self.N):
            x = i * (sw + gap)
            self.items.append(self.create_rectangle(x, 2, x + sw, h - 2,
                                                    outline="", fill=self.app.P["bg"]))

    def _loop(self):
        d = self.target - self.cur
        self.cur += d * 0.2 if abs(d) > 0.05 else d
        self.n += 1
        P = self.app.P
        self.configure(bg=P["panel"])
        lit = self.cur / 100.0 * self.N
        full = int(lit)
        blink = (self.n // 8) % 2
        off = mix(P["panel"], P["edge_hi"], 0.18)
        for i, it in enumerate(self.items):
            f = i / self.N
            base = P["ok"] if f < 0.6 else (P["accent"] if f < 0.85 else P["hot"])
            if i < full:
                col = base
            elif i == full and lit > full:
                col = base if blink else mix(base, P["panel"], 0.6)
            else:
                col = off
            self.itemconfig(it, fill=col)
        self.after(33, self._loop)


class Tracer(tk.Canvas):
    """Линия под шапкой: по ней периодически пролетает «трассер» пули."""
    N = 120

    def __init__(self, master, app):
        super().__init__(master, height=3, highlightthickness=0, bd=0)
        self.app, self.phase, self.items = app, 0.0, []
        self.bind("<Configure>", self._rebuild)

    def _rebuild(self, _e=None):
        self.delete("all")
        self.items = []
        w = max(self.winfo_width(), 1)
        seg = w / self.N
        for i in range(self.N):
            self.items.append(self.create_rectangle(
                i * seg, 0, (i + 1) * seg + 1, 3, outline="", fill=self.app.P["bg"]))

    def tick(self):
        P = self.app.P
        self.configure(bg=P["bg"])
        pos = self.phase * 1.5 - 0.25
        for i, it in enumerate(self.items):
            x = i / self.N
            t = math.exp(-((x - pos) ** 2) / 0.0015)
            base = mix(P["edge_lo"], P["edge_hi"], 0.5)
            self.itemconfig(it, fill=mix(base, P["accent2"], t))
        self.phase = (self.phase + 0.013) % 1.0


class Crosshair(tk.Canvas):
    """Прицел в шапке: «дышит» и раз в пару секунд делает отдачу."""

    def __init__(self, master, app):
        super().__init__(master, width=48, height=48, highlightthickness=0, bd=0)
        self.app, self.t = app, 0.0
        self.lines = [self.create_line(0, 0, 0, 0, width=2) for _ in range(4)]
        self.dot = self.create_rectangle(0, 0, 0, 0, outline="")

    def tick(self):
        P = self.app.P
        self.configure(bg=P["bg"])
        self.t += 0.1
        kick = max(0.0, 1 - (time.time() % 3.5) / 0.3)
        gap = 5 + 2 * (math.sin(self.t) + 1) / 2 + 9 * kick
        ln, c = 9, 24
        col = P["ok"]
        coords = [(c - gap - ln, c, c - gap, c), (c + gap, c, c + gap + ln, c),
                  (c, c - gap - ln, c, c - gap), (c, c + gap, c, c + gap + ln)]
        for it, co in zip(self.lines, coords):
            self.coords(it, *co)
            self.itemconfig(it, fill=col)
        self.coords(self.dot, c - 1, c - 1, c + 1, c + 1)
        self.itemconfig(self.dot, fill=col)


# ============================================================
#  ГЛАВНОЕ ОКНО
# ============================================================

class App(tk.Tk):
    def update_drivers_via_windows_update(self):
        # Команда для установки модуля (если нужно) и запуска обновления драйверов
        ps_script = (
            "if (-not (Get-Module -ListAvailable -Name PSWindowsUpdate)) { "
            "Install-Module -Name PSWindowsUpdate -Force -Confirm:$false }; "
            "Import-Module PSWindowsUpdate; "
            "Get-WindowsUpdate -MicrosoftUpdate -Category Driver -Install -AcceptAll -IgnoreReboot"
        )

        # Экранируем кавычки для вложенного вызова
        ps_command = ps_script.replace("'", "''")
        full_command = f"Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile', '-Command', '{ps_command}'"

        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", full_command], check=True, creationflags=0x08000000)
            messagebox.showinfo(APP_TITLE, "Запрос на обновление драйверов отправлен.\n"
                                           "Подтвердите UAC и дождитесь завершения.")
        except subprocess.CalledProcessError as e:
            messagebox.showerror(APP_TITLE, f"Ошибка: {e}")

    def install_drivers_from_folder(self):
        # 1. Просим пользователя выбрать папку с драйверами
        folder = filedialog.askdirectory(title="Выберите папку с драйверами (.inf)")
        if not folder:
            return

        # 2. Формируем команду pnputil для установки всех .inf файлов в папке и подпапках
        #    /subdirs - искать в подпапках, /install - установить на подходящие устройства
        command = f'pnputil /add-driver "{folder}\\*.inf" /subdirs /install'

        # 3. Запускаем с правами администратора
        self._run_as_admin(command, "Установка драйверов")

    def _run_as_admin(self, command, operation_name):
        """Запускает команду PowerShell с повышением прав (UAC)."""
        try:
            # Используем Start-Process с -Verb RunAs для запроса прав администратора
            ps_command = f"Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile', '-Command', '{command}'"

            # Запускаем. Окно UAC появится у пользователя.
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_command],
                check=True,
                creationflags=0x08000000  # CREATE_NO_WINDOW для самого вызова
            )
            messagebox.showinfo(APP_TITLE, f"Команда для «{operation_name}» отправлена.\n"
                                           "Подтвердите запрос прав администратора (UAC) и следите за ходом установки.")
        except subprocess.CalledProcessError as e:
            messagebox.showerror(APP_TITLE, f"Не удалось запустить операцию: {e}")
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} v{APP_VERSION}")
        self.geometry("1080x740")
        self.minsize(860, 600)
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        self.theme_name = "cs16"
        self.P = dict(THEMES[self.theme_name])

        self.text_widgets, self.fx_widgets, self.tabs = [], [], {}
        self._monitor_job = None
        self._last_usb_set = set()
        self.tray = None
        self._summary_data = {}
        self._disk0 = self._net0 = None
        self._io_time = time.time()

        # состояние анимаций текста
        self._queues, self._active, self._jobs = {}, set(), {}
        self._cursor, self._fades, self._scr = {}, {}, {}
        self._tag_n = 0
        self._status_kind = "muted"
        self._pulse = 0.0
        self._title_blink = None

        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass

        self._build_ui()
        self._apply_theme()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._fade_in()
        self._fx_tick()
        self._boot()
        self.after(150, self.refresh_summary)
        self.after(300, self.refresh_hardware)

    # ---------------- Хелперы ----------------

    def _btn(self, parent, text, cmd):
        b = CSButton(parent, self, text, cmd)
        self.fx_widgets.append(b)
        return b

    def _make_text(self, parent, **pack_kw):
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True, **pack_kw)
        sb = ttk.Scrollbar(box, orient="vertical")
        sb.pack(side="right", fill="y")
        t = tk.Text(box, wrap="word", font=("Consolas", 10), bd=0, relief="flat",
                    padx=12, pady=10, highlightthickness=1,
                    yscrollcommand=sb.set, state="disabled")
        sb.config(command=t.yview)
        t.pack(side="left", fill="both", expand=True)
        self.text_widgets.append(t)
        return t

    # ---------------- UI ----------------

    def _build_ui(self):
        header = ttk.Frame(self, padding=(14, 10, 12, 6))
        header.pack(fill="x")

        self.cross = Crosshair(header, self)
        self.cross.pack(side="right")

        left = ttk.Frame(header)
        left.pack(side="left")
        self.lbl_title = ttk.Label(left, text="MOTHERBOARD INFO PRO",
                                   style="Title.TLabel")
        self.lbl_title.pack(anchor="w")
        self.lbl_summary = ttk.Label(left, text="", style="Summary.TLabel",
                                     justify="left")
        self.lbl_summary.pack(anchor="w", pady=(4, 0))

        self.tracer = Tracer(self, self)
        self.tracer.pack(fill="x")

        bar = ttk.Frame(self, padding=(10, 8, 10, 8))
        bar.pack(fill="x")
        self._btn(bar, "ОБНОВИТЬ ВСЁ", self.refresh_hardware).pack(side="left")
        self._btn(bar, "ОБНОВИТЬ USB", self.refresh_usb).pack(side="left", padx=6)
        self._btn(bar, "ТЕМА", self.toggle_theme).pack(side="left")
        self._btn(bar, "ЭКСПОРТ HTML", self.export_html).pack(side="left", padx=6)
        if HAS_TRAY:
            self._btn(bar, "В ТРЕЙ", self.minimize_to_tray).pack(side="right")

        self.status = ttk.Label(bar, text="Готово", style="Status.TLabel",
                                width=28, anchor="e")
        self.status.pack(side="right", padx=12)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        names = ["Сводка", "Материнка", "Процессор", "Память", "Видеокарта",
                 "Диски", "Сеть", "USB", "PCI", "Драйверы", "Мониторинг", "Тесты"]
        for name in names:
            frame = ttk.Frame(self.nb)
            self.nb.add(frame, text=name)
            if name == "Мониторинг":
                self._build_monitor_tab(frame)
            elif name == "Тесты":
                self._build_test_tab(frame)
            else:
                self.tabs[name] = self._make_text(frame, padx=6, pady=6)

    def _build_test_tab(self, frame):
        top = ttk.Frame(frame, padding=8)
        top.pack(fill="x")
        self._btn(top, "ТЕСТ ДИСКА", self.disk_test).pack(side="left", padx=4)
        self._btn(top, "CPU BENCHMARK", self.cpu_bench).pack(side="left", padx=4)
        self._btn(top, "ТЕСТ СЕТИ", self.net_test).pack(side="left", padx=4)
        self._btn(top, "ТЕСТ USB", self.usb_test).pack(side="left", padx=4)
        self._btn(top, "ОЧИСТИТЬ",
                  lambda: self._write("Тесты", "", animate=False)).pack(side="right", padx=4)
        self.tabs["Тесты"] = self._make_text(frame, padx=6, pady=(0, 6))

    def _build_monitor_tab(self, frame):
        pad = ttk.Frame(frame, padding=15)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        self.mon_vars = {}
        for i, (label, key) in enumerate([("CPU", "cpu"), ("RAM", "ram"),
                                          ("DISK", "disk"), ("NET", "net")]):
            card = ttk.Frame(pad, style="Card.TFrame", padding=(16, 12))
            card.grid(row=i, column=0, sticky="we", pady=6)
            card.columnconfigure(1, weight=1)
            ttk.Label(card, text=label, width=6,
                      style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
            bar = SegBar(card, self)
            bar.grid(row=0, column=1, sticky="we", padx=14)
            var = tk.StringVar(value="—")
            ttk.Label(card, textvariable=var, width=34,
                      style="CardMono.TLabel").grid(row=0, column=2, sticky="w")
            self.mon_vars[key + "_bar"] = bar
            self.mon_vars[key + "_var"] = var

        ttk.Label(pad, style="Hint.TLabel",
                  text=("Обновление раз в секунду."
                        + ("" if HAS_PSUTIL else
                           "\n! Установите psutil: pip install psutil"))
                  ).grid(row=4, column=0, pady=(16, 0), sticky="w")
        self._start_monitor()

    def _select_tab(self, name):
        for i in range(self.nb.index("end")):
            if self.nb.tab(i, "text") == name:
                self.nb.select(i)
                return

    # ---------------- Анимации ----------------

    def _fade_in(self, a=0.0):
        try:
            self.attributes("-alpha", a)
        except tk.TclError:
            return
        if a < 1.0:
            self.after(15, lambda: self._fade_in(min(1.0, a + 0.08)))

    def _boot(self):
        """Заставка: консоль CS печатает загрузку, затем «шторка» уезжает вверх."""
        ov = tk.Frame(self, bg="#000000")
        ov.place(x=0, y=0, relwidth=1, relheight=1)
        ov.lift()
        t = tk.Text(ov, bg="#000000", fg="#5ee04a", font=("Consolas", 12), bd=0,
                    highlightthickness=0, padx=28, pady=28, cursor="arrow",
                    insertwidth=0)
        t.pack(fill="both", expand=True)
        full = "\n".join(BOOT_LINES)
        st = {"pos": 0, "done": False}

        def wipe(h=1.0):
            if h <= 0.02:
                ov.destroy()
                return
            ov.place_configure(relheight=h)
            self.after(14, lambda: wipe(h - 0.07))

        def finish(_e=None):
            if st["done"]:
                return
            st["done"] = True
            wipe()

        def step():
            if st["done"]:
                return
            n = 3
            chunk = full[st["pos"]:st["pos"] + n]
            if t.get("end-2c") == "█":
                t.delete("end-2c")
            t.insert("end-1c", chunk)
            st["pos"] += n
            if st["pos"] < len(full):
                t.insert("end-1c", "█")
                self.after(10, step)
            else:
                self.after(450, finish)

        ov.bind("<Button-1>", finish)
        t.bind("<Button-1>", finish)
        self.bind("<Key>", finish)
        step()

    def _fx_tick(self):
        try:
            self.tracer.tick()
            self.cross.tick()
            self._pulse += 0.18
            if self._status_kind == "warn":
                k = (math.sin(self._pulse) + 1) / 2
                self.status.config(foreground=mix(self.P["accent"], self.P["bg"], k * 0.7))
            blink = int(time.time() * 2) % 2
            if blink != self._title_blink:
                self._title_blink = blink
                self.lbl_title.config(
                    text="MOTHERBOARD INFO PRO" + ("_" if blink else " "))
        except tk.TclError:
            return
        self.after(40, self._fx_tick)

    def _scramble(self, setter, text, key, step=2, delay=22):
        """Эффект «расшифровки»: случайные символы по очереди превращаются в текст."""
        job = self._scr.pop(key, None)
        if job:
            self.after_cancel(job)

        def frame(n=0):
            if n >= len(text):
                setter(text)
                self._scr.pop(key, None)
                return
            out = "".join(ch if (i < n or ch in " \n") else random.choice(SCRAMBLE_CHARS)
                          for i, ch in enumerate(text))
            setter(out)
            self._scr[key] = self.after(delay, lambda: frame(n + step))

        frame()

    def _fade_tag(self, w, tag="new", add_all=False, steps=18):
        key = (w, tag)
        old = self._fades.pop(key, None)
        if old:
            self.after_cancel(old)
        w.tag_configure(tag, foreground=self.P["accent2"])
        if add_all:
            w.tag_add(tag, "1.0", "end")

        def step(k=0):
            if k >= steps:
                try:
                    w.tag_delete(tag)
                except tk.TclError:
                    pass
                self._fades.pop(key, None)
                return
            w.tag_configure(tag, foreground=mix(self.P["accent2"], self.P["fg"], k / steps))
            self._fades[key] = self.after(28, lambda: step(k + 1))

        step()

    def _on_tab_changed(self, _e=None):
        try:
            name = self.nb.tab(self.nb.select(), "text")
        except tk.TclError:
            return
        w = self.tabs.get(name)
        if w is not None and w not in self._active and w.get("1.0", "end").strip():
            self._fade_tag(w, add_all=True, steps=12)

    # ----- движок печати текста (с очередью и курсором) -----

    def _enqueue(self, w, text, tag):
        self._queues.setdefault(w, []).append((text, tag))
        if w not in self._active:
            self._active.add(w)
            self._pump(w, None, 0)

    def _pump(self, w, cur, pos):
        q = self._queues.get(w, [])
        w.config(state="normal")
        if self._cursor.get(w):
            w.delete("end-2c")
            self._cursor[w] = False
        if cur is None:
            if not q:
                self._active.discard(w)
                w.config(state="disabled")
                self._highlight(w)
                return
            cur, pos = q.pop(0), 0
        text, tag = cur
        n = max(2, math.ceil(len(text) / 28))
        w.insert("end-1c", text[pos:pos + n], tag)
        pos += n
        done = pos >= len(text)
        if not done or q:
            w.insert("end-1c", "█", tag)
            self._cursor[w] = True
        w.see("end")
        w.config(state="disabled")
        if done:
            self._fade_tag(w, tag=tag)
            cur = None
        self._jobs[w] = self.after(16, lambda: self._pump(w, cur, pos))

    def _cancel_typing(self, w):
        job = self._jobs.pop(w, None)
        if job:
            self.after_cancel(job)
        self._queues[w] = []
        self._active.discard(w)
        self._cursor[w] = False
        for key in [k for k in self._fades if k[0] is w]:
            self.after_cancel(self._fades.pop(key))

    def _highlight(self, w):
        for tg in ("hdr", "bad", "good"):
            w.tag_remove(tg, "1.0", "end")
        for i, line in enumerate(w.get("1.0", "end").split("\n"), 1):
            s = line.strip()
            if s.startswith("===") or s.startswith("---"):
                tg = "hdr"
            elif (s.startswith("!") or "НЕ ОТВЕЧАЕТ" in s or "ОШИБКА" in s
                  or "Ошибка" in s or "НЕ РАЗРЕШАЕТСЯ" in s):
                tg = "bad"
            elif s.endswith("OK") or "в норме" in s or "в порядке" in s:
                tg = "good"
            else:
                continue
            w.tag_add(tg, f"{i}.0", f"{i}.end")

    # ---------------- Мониторинг ----------------

    def _start_monitor(self):
        if not HAS_PSUTIL:
            self.mon_vars["cpu_var"].set("нет psutil")
            return
        try:
            self._disk0 = psutil.disk_io_counters()
            self._net0 = psutil.net_io_counters()
            self._io_time = time.time()
        except Exception:
            self._disk0 = self._net0 = None
        self._monitor_tick()

    def _monitor_tick(self):
        if not HAS_PSUTIL:
            return
        try:
            cpu = psutil.cpu_percent(interval=None)
            self.mon_vars["cpu_bar"].set(cpu)
            self.mon_vars["cpu_var"].set(f"{cpu:5.1f} %   ({psutil.cpu_count()} потоков)")

            vm = psutil.virtual_memory()
            self.mon_vars["ram_bar"].set(vm.percent)
            self.mon_vars["ram_var"].set(
                f"{vm.percent:5.1f} %   ({vm.used/1e9:.1f}/{vm.total/1e9:.1f} GB)")

            now = time.time()
            dt = max(now - self._io_time, 0.1)
            try:
                d = psutil.disk_io_counters()
                n = psutil.net_io_counters()
                if self._disk0 and d:
                    dr = (d.read_bytes - self._disk0.read_bytes) / dt / 1e6
                    dw = (d.write_bytes - self._disk0.write_bytes) / dt / 1e6
                    self.mon_vars["disk_bar"].set(min(100, dr + dw))
                    self.mon_vars["disk_var"].set(f"R {dr:6.1f} MB/s  W {dw:6.1f} MB/s")
                if self._net0 and n:
                    sr = (n.bytes_recv - self._net0.bytes_recv) / dt / 1e6
                    st = (n.bytes_sent - self._net0.bytes_sent) / dt / 1e6
                    self.mon_vars["net_bar"].set(min(100, sr + st))
                    self.mon_vars["net_var"].set(f"↓ {sr:6.2f}  ↑ {st:6.2f} MB/s")
                self._disk0, self._net0, self._io_time = d, n, now
            except Exception:
                pass
        except Exception:
            pass
        self._monitor_job = self.after(1000, self._monitor_tick)

    # ---------------- Обновление данных ----------------

    def refresh_summary(self):
        def worker():
            data = run_ps(PS_SUMMARY, timeout=30).splitlines()
            if len(data) >= 4:
                self._summary_data = {
                    "sys": data[0], "cpu": data[1], "ram": data[2], "os": data[3],
                    "mb": data[4] if len(data) > 4 else "",
                }
                sd = self._summary_data
                txt = f"{sd['sys']}\n{sd['cpu']} • {sd['ram']} RAM\n{sd['os']}"
                self.after(0, lambda: self._scramble(
                    lambda s: self.lbl_summary.config(text=s), txt, "sum", step=2))
                self.after(0, self._write_summary_tab)
        threading.Thread(target=worker, daemon=True).start()

    def _write_summary_tab(self):
        sd = self._summary_data
        lines = [
            "=== СВОДКА О СИСТЕМЕ ===",
            "",
            f"Устройство : {sd.get('sys','—')}",
            f"Материнка  : {sd.get('mb','—')}",
            f"Процессор  : {sd.get('cpu','—')}",
            f"Память     : {sd.get('ram','—')}",
            f"ОС         : {sd.get('os','—')}",
            "",
            "--- Быстрые ссылки на драйверы ---",
        ]
        lines.extend(self._detect_vendor(sd.get("sys", ""))["links"])
        self._write("Сводка", "\n".join(lines))

    def _detect_vendor(self, sys_line):
        s = sys_line.lower()
        if "hp" in s or "victus" in s or "omen" in s or "pavilion" in s:
            return {"name": "HP", "links": [
                "HP: https://support.hp.com/drivers",
                "  → введите модель ноутбука (напр. 15-fa0xxx)"]}
        if "lenovo" in s or "thinkpad" in s or "ideapad" in s or "legion" in s:
            return {"name": "Lenovo", "links": ["Lenovo: https://pcsupport.lenovo.com/"]}
        if "dell" in s or "xps" in s or "latitude" in s or "inspiron" in s:
            return {"name": "Dell", "links": ["Dell: https://www.dell.com/support/home"]}
        if "asus" in s or "rog" in s or "tuf" in s or "zenbook" in s:
            return {"name": "ASUS", "links": ["ASUS: https://www.asus.com/support/"]}
        if "acer" in s or "predator" in s or "nitro" in s:
            return {"name": "Acer", "links": ["Acer: https://www.acer.com/support"]}
        if "msi" in s or "micro-star" in s:
            return {"name": "MSI", "links": ["MSI: https://www.msi.com/support"]}
        return {"name": "Unknown", "links": [
            "Производитель не распознан — ищите драйверы на сайте вендора ПК."]}

    def refresh_hardware(self):
        self._set_status("Чтение данных...", "warn")

        def worker():
            cmds = [("Материнка", PS_MB), ("Процессор", PS_CPU), ("Память", PS_RAM),
                    ("Видеокарта", PS_GPU), ("Диски", PS_DISKS), ("Сеть", PS_NET),
                    ("USB", PS_USB), ("PCI", PS_PCI), ("Драйверы", PS_DRIVERS)]
            for name, cmd in cmds:
                data = run_ps(cmd)
                self.after(0, lambda n=name, d=data: self._write(n, d))
            self.after(0, lambda: self._set_status("Готово", "ok"))

        threading.Thread(target=worker, daemon=True).start()

    def refresh_usb(self):
        self._set_status("Обновление USB...", "warn")

        def worker():
            data = run_ps(PS_USB)
            current = set()
            for line in data.splitlines():
                line = line.strip()
                if line.startswith("- ") and "USB" not in line[:5]:
                    current.add(line[2:])
            new = current - self._last_usb_set
            if new and self._last_usb_set:
                data += "\n\n=== НОВЫЕ УСТРОЙСТВА ===\n"
                for d in sorted(new):
                    data += f" + {d}\n"
            self._last_usb_set = current
            self.after(0, lambda: self._write("USB", data))
            self.after(0, lambda: self._set_status("USB обновлено", "ok"))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- Тесты ----------------

    def disk_test(self):
        self._select_tab("Тесты")
        self._append("Тесты", "\n=== ТЕСТ СКОРОСТИ ДИСКА ===\n")

        def worker():
            size_mb = 200
            chunk = os.urandom(1024 * 1024)
            path = os.path.join(tempfile.gettempdir(), "_mb_speed_test.bin")
            try:
                self.after(0, lambda: self._append(
                    "Тесты", f"Файл: {path}\nРазмер: {size_mb} MB\n"))
                t0 = time.time()
                with open(path, "wb") as f:
                    for _ in range(size_mb):
                        f.write(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                t1 = time.time()
                with open(path, "rb") as f:
                    while f.read(1024 * 1024):
                        pass
                t2 = time.time()
                w = size_mb / max(t1 - t0, 1e-6)
                r = size_mb / max(t2 - t1, 1e-6)
                msg = f"Запись : {w:7.1f} MB/s\nЧтение : {r:7.1f} MB/s\n"
                self.after(0, lambda m=msg: self._append("Тесты", m))
            except Exception as e:
                self.after(0, lambda err=e: self._append("Тесты", f"Ошибка: {err}\n"))
            finally:
                try:
                    os.remove(path)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def cpu_bench(self):
        self._select_tab("Тесты")
        self._append("Тесты", "\n=== CPU BENCHMARK ===\n")

        def worker():
            n = 20_000_000
            self.after(0, lambda: self._append("Тесты", f"Выполняю {n:,} итераций...\n"))
            t0 = time.time()
            s = 0
            for i in range(n):
                s += (i * i) % 7
            dt = time.time() - t0
            mops = n / dt / 1e6
            msg = (f"Время   : {dt:6.2f} сек\n"
                   f"Скорость: {mops:6.1f} млн итераций/сек\n"
                   f"(результат проверки: {s})\n"
                   f"Ориентир: i5-12450H ≈ 25–40 Mops, Ryzen 5 5600 ≈ 30–45 Mops\n")
            self.after(0, lambda m=msg: self._append("Тесты", m))

        threading.Thread(target=worker, daemon=True).start()

    def net_test(self):
        self._select_tab("Тесты")
        self._append("Тесты", "\n=== ТЕСТ СЕТИ ===\n")

        def worker():
            results = []
            gw = run_ps(
                "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -EA SilentlyContinue | "
                "Select-Object -First 1).NextHop", timeout=15).strip()
            if gw:
                r = run_ps(f"Test-Connection -Count 2 -Quiet -ComputerName {gw}",
                           timeout=20).strip()
                ok = r.lower().startswith("true")
                results.append(f"Шлюз {gw:15s} : {'OK' if ok else 'НЕ ОТВЕЧАЕТ'}")

            r = run_ps("Test-Connection -Count 2 -Quiet -ComputerName 8.8.8.8",
                       timeout=20).strip()
            ok = r.lower().startswith("true")
            results.append(f"Пинг 8.8.8.8     : {'OK' if ok else 'НЕ ОТВЕЧАЕТ'}")

            r = run_ps("(Resolve-DnsName google.com -EA SilentlyContinue | "
                       "Select-Object -First 1).IPAddress", timeout=20).strip()
            results.append(f"DNS google.com   : {r if r else 'НЕ РАЗРЕШАЕТСЯ'}")

            r = run_ps(
                "try { $r = Invoke-WebRequest -Uri 'https://www.google.com' "
                "-UseBasicParsing -TimeoutSec 8; 'HTTP ' + $r.StatusCode } "
                "catch { 'HTTP ОШИБКА: ' + $_.Exception.Message }",
                timeout=20).strip()
            results.append(f"HTTPS google.com : {r}")

            info = run_ps(
                "Get-NetAdapter | Where-Object Status -eq 'Up' | "
                "ForEach-Object { \"$($_.Name)  $($_.LinkSpeed)  "
                "$($_.MacAddress)\" }", timeout=15).strip()
            results += ["", "Активные адаптеры:"]
            for line in (info.splitlines() if info else ["  —"]):
                results.append(f"  {line}")

            out = "\n".join(results) + "\n"
            self.after(0, lambda: self._append("Тесты", out))

        threading.Thread(target=worker, daemon=True).start()

    def usb_test(self):
        self._select_tab("Тесты")
        self._append("Тесты", "\n=== ТЕСТ USB ===\n")

        def worker():
            data = run_ps(PS_TEST, timeout=30)
            self.after(0, lambda: self._append("Тесты", data + "\n"))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- Экспорт ----------------

    def export_html(self):
        fn = filedialog.asksaveasfilename(
            defaultextension=".html",
            initialfile=f"mbinfo_{datetime.now():%Y%m%d_%H%M}.html",
            filetypes=[("HTML", "*.html"), ("Все файлы", "*.*")])
        if not fn:
            return
        try:
            P = THEMES["cs16"]
            parts = [
                "<!DOCTYPE html><html><head><meta charset='utf-8'>",
                f"<title>{APP_TITLE} — {datetime.now():%Y-%m-%d %H:%M}</title>",
                f"<style>body{{font-family:Consolas,monospace;background:{P['panel']};"
                f"color:{P['fg']};padding:24px;}}h1{{color:{P['accent']};}}"
                f"h2{{color:{P['accent']};border-bottom:1px solid {P['edge_hi']};"
                f"padding-bottom:4px;}}pre{{background:{P['bg']};"
                f"border:1px solid {P['edge_hi']};padding:12px;white-space:pre-wrap;}}"
                f"</style></head><body>",
                f"<h1>{APP_TITLE}</h1>",
                f"<p>Сгенерировано: {datetime.now():%Y-%m-%d %H:%M:%S}</p>",
            ]
            for name, widget in self.tabs.items():
                content = widget.get("1.0", "end").replace("█", "").rstrip()
                if not content:
                    continue
                safe = (content.replace("&", "&amp;").replace("<", "&lt;")
                        .replace(">", "&gt;"))
                parts.append(f"<h2>{name}</h2><pre>{safe}</pre>")
            parts.append("</body></html>")
            with open(fn, "w", encoding="utf-8") as f:
                f.write("\n".join(parts))
            messagebox.showinfo(APP_TITLE, f"Отчёт сохранён:\n{fn}")
            try:
                webbrowser.open(fn)
            except Exception:
                pass
        except Exception as e:
            messagebox.showerror(APP_TITLE, f"Не удалось сохранить: {e}")

    # ---------------- Тема ----------------

    def toggle_theme(self):
        self.theme_name = "cs2" if self.theme_name == "cs16" else "cs16"
        old, new = dict(self.P), THEMES[self.theme_name]
        steps = 10

        def step(k=1):
            self.P = {key: mix(old[key], new[key], k / steps) for key in new}
            self._apply_theme()
            if k < steps:
                self.after(20, lambda: step(k + 1))

        step()

    def _apply_theme(self):
        P, s = self.P, self.style
        self.configure(bg=P["bg"])
        s.configure(".", background=P["bg"], foreground=P["fg"])
        s.configure("TFrame", background=P["bg"])
        s.configure("TLabel", background=P["bg"], foreground=P["fg"])
        s.configure("Title.TLabel", background=P["bg"], foreground=P["accent"],
                    font=("Consolas", 10, "bold"))
        s.configure("Summary.TLabel", background=P["bg"], foreground=P["accent2"],
                    font=("Consolas", 11, "bold"))
        s.configure("Status.TLabel", background=P["bg"], foreground=P["muted"],
                    font=("Consolas", 10))
        s.configure("Hint.TLabel", background=P["bg"], foreground=P["muted"])
        s.configure("Card.TFrame", background=P["panel"])
        s.configure("CardTitle.TLabel", background=P["panel"], foreground=P["fg"],
                    font=("Tahoma", 11, "bold"))
        s.configure("CardMono.TLabel", background=P["panel"], foreground=P["accent"],
                    font=("Consolas", 10, "bold"))

        s.configure("TNotebook", background=P["bg"], borderwidth=0,
                    tabmargins=(0, 4, 0, 0))
        s.configure("TNotebook.Tab", background=P["panel2"], foreground=P["muted"],
                    padding=(14, 6), borderwidth=1, focuscolor=P["panel2"],
                    lightcolor=P["edge_hi"], darkcolor=P["edge_lo"],
                    bordercolor=P["edge_lo"], font=("Tahoma", 9, "bold"))
        s.map("TNotebook.Tab",
              background=[("selected", P["panel"]), ("active", P["sel"])],
              foreground=[("selected", P["accent"]), ("active", P["fg"])])

        s.configure("Vertical.TScrollbar", background=P["panel2"],
                    troughcolor=P["panel"], bordercolor=P["edge_lo"],
                    arrowcolor=P["accent"], lightcolor=P["edge_hi"],
                    darkcolor=P["edge_lo"], gripcount=0)
        s.map("Vertical.TScrollbar", background=[("active", P["sel"])])

        for w in self.text_widgets:
            try:
                w.configure(bg=P["panel"], fg=P["fg"], insertbackground=P["accent"],
                            selectbackground=P["accent"], selectforeground=P["panel"],
                            highlightbackground=P["edge_lo"], highlightcolor=P["edge_hi"])
                w.tag_configure("hdr", foreground=P["accent"],
                                font=("Consolas", 10, "bold"))
                w.tag_configure("bad", foreground=P["hot"])
                w.tag_configure("good", foreground=P["ok"])
            except tk.TclError:
                pass

        for b in self.fx_widgets:
            b.recolor()
        if self._status_kind != "warn":
            self.status.config(foreground=self._status_color(self._status_kind))

    # ---------------- Трей ----------------

    def minimize_to_tray(self):
        if not HAS_TRAY:
            messagebox.showinfo(APP_TITLE, "Установите pystray и Pillow:\n"
                                           "pip install pystray Pillow")
            return
        if self.tray is None:
            self._create_tray()
        self.withdraw()

    def _create_tray(self):
        img = Image.new("RGB", (64, 64), (29, 34, 24))
        d = ImageDraw.Draw(img)
        d.rectangle([6, 6, 57, 57], outline=(255, 160, 0), width=4)
        d.line([32, 14, 32, 50], fill=(94, 224, 74), width=3)
        d.line([14, 32, 50, 32], fill=(94, 224, 74), width=3)
        menu = pystray.Menu(
            pystray.MenuItem("Показать", self._tray_show, default=True),
            pystray.MenuItem("Выход", self._tray_quit))
        self.tray = pystray.Icon("MBI", img, APP_TITLE, menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _tray_show(self, icon=None, item=None):
        self.after(0, self.deiconify)
        self.after(0, self.lift)
        self.after(0, self.focus_force)

    def _tray_quit(self, icon=None, item=None):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.after(0, self.destroy)

    def _on_close(self):
        if HAS_TRAY and self.tray:
            self.withdraw()
        else:
            self._shutdown()

    def _shutdown(self):
        if self._monitor_job:
            try:
                self.after_cancel(self._monitor_job)
            except Exception:
                pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()

    # ---------------- Запись текста ----------------

    def _write(self, tab, text, animate=True):
        w = self.tabs.get(tab)
        if not w:
            return
        self._cancel_typing(w)
        w.config(state="normal")
        w.delete("1.0", "end")
        if not text:
            w.config(state="disabled")
            return
        if not animate:
            w.insert("1.0", text)
            w.config(state="disabled")
            self._highlight(w)
            return
        w.config(state="disabled")
        self._enqueue(w, text, "new")

    def _append(self, tab, text):
        w = self.tabs.get(tab)
        if not w:
            return
        self._tag_n += 1
        self._enqueue(w, text, f"a{self._tag_n}")

    def _status_color(self, kind):
        return {"ok": self.P["ok"], "warn": self.P["accent"]}.get(kind, self.P["muted"])

    def _set_status(self, text, kind="muted"):
        self._status_kind = kind
        self.status.config(foreground=self._status_color(kind))
        self._scramble(lambda s: self.status.config(text=s), text, "st",
                       step=1, delay=18)


# ============================================================
if __name__ == "__main__":
    App().mainloop()
