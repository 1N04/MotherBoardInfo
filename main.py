# -*- coding: utf-8 -*-
"""
MotherBoard Info Pro — расширенная диагностика ПК/ноутбука.
Зависимости (опционально, но рекомендую):
    pip install psutil pystray Pillow
Сборка:
    pyinstaller --onefile --noconsole --noupx --name MotherBoardInfoPro motherboard_pro.py
"""

import tkinter as tk
from tkinter import ttk, scrolledtext, filedialog, messagebox
import subprocess, sys, threading, os, time, shutil, tempfile, webbrowser
from datetime import datetime

# ---------- Опциональные зависимости ----------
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

# ---------- Константы ----------
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PS_EXE = shutil.which("pwsh") or "powershell"
APP_TITLE = "MotherBoard Info Pro"
APP_VERSION = "1.1"


# ============================================================
#  ЗАПУСК POWERSHELL (UTF-8)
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


# ============================================================
#  POWERSHELL СКРИПТЫ
# ============================================================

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
#  ГЛАВНОЕ ОКНО
# ============================================================

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} v{APP_VERSION}")
        self.geometry("1080x740")
        self.minsize(860, 600)

        self.dark_mode = False
        self.text_widgets = []
        self.tabs = {}
        self._monitor_job = None
        self._last_usb_set = set()
        self.tray = None
        self._summary_data = {}
        self._disk0 = None
        self._net0 = None
        self._io_time = time.time()

        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass

        self._build_ui()
        self._apply_theme()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.after(150, self.refresh_summary)
        self.after(300, self.refresh_hardware)

    # ---------------- UI ----------------

    def _build_ui(self):
        # ---- Верхняя сводка ----
        header = ttk.Frame(self, padding=(12, 10, 12, 6))
        header.pack(fill="x")

        self.lbl_summary = ttk.Label(header, text="Загрузка...",
                                     style="Summary.TLabel", justify="left")
        self.lbl_summary.pack(side="left")

        # ---- Кнопки ----
        bar = ttk.Frame(self, padding=(8, 0, 8, 6))
        bar.pack(fill="x")

        ttk.Button(bar, text="🔄 Обновить всё",
                   command=self.refresh_hardware).pack(side="left")
        ttk.Button(bar, text="🔌 Обновить USB",
                   command=self.refresh_usb).pack(side="left", padx=4)
        ttk.Button(bar, text="🌓 Тема",
                   command=self.toggle_theme).pack(side="left", padx=4)
        ttk.Button(bar, text="💾 Экспорт HTML",
                   command=self.export_html).pack(side="left", padx=4)

        if HAS_TRAY:
            ttk.Button(bar, text="📌 В трей",
                       command=self.minimize_to_tray).pack(side="right")

        self.status = ttk.Label(bar, text="Готово", foreground="gray")
        self.status.pack(side="right", padx=10)

        # ---- Вкладки ----
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        tab_defs = [
            ("Сводка",       None),
            ("Материнка",    PS_MB),
            ("Процессор",    PS_CPU),
            ("Память",       PS_RAM),
            ("Видеокарта",   PS_GPU),
            ("Диски",        PS_DISKS),
            ("Сеть",         PS_NET),
            ("USB",          PS_USB),
            ("PCI",          PS_PCI),
            ("Драйверы",     PS_DRIVERS),
            ("Мониторинг",   None),
            ("Тесты",        None),
        ]

        for name, cmd in tab_defs:
            frame = ttk.Frame(self.nb)
            self.nb.add(frame, text=name)
            if name == "Мониторинг":
                self._build_monitor_tab(frame)
            elif name == "Сводка":
                self._build_summary_tab(frame)
            elif name == "Тесты":
                self._build_test_tab(frame)
            else:
                txt = scrolledtext.ScrolledText(frame, wrap="word",
                                                font=("Consolas", 10))
                txt.pack(fill="both", expand=True)
                self.text_widgets.append(txt)
                self.tabs[name] = txt

    def _build_summary_tab(self, frame):
        txt = scrolledtext.ScrolledText(frame, wrap="word",
                                        font=("Consolas", 10))
        txt.pack(fill="both", expand=True)
        self.text_widgets.append(txt)
        self.tabs["Сводка"] = txt

    def _build_test_tab(self, frame):
        top = ttk.Frame(frame, padding=8)
        top.pack(fill="x")

        ttk.Button(top, text="💾 Тест диска",
                   command=self.disk_test).pack(side="left", padx=4)
        ttk.Button(top, text="🧮 CPU Benchmark",
                   command=self.cpu_bench).pack(side="left", padx=4)
        ttk.Button(top, text="🌐 Тест сети",
                   command=self.net_test).pack(side="left", padx=4)
        ttk.Button(top, text="🔌 Тест USB",
                   command=self.usb_test).pack(side="left", padx=4)
        ttk.Button(top, text="🧹 Очистить",
                   command=lambda: self._write("Тесты", "")).pack(side="right", padx=4)

        txt = scrolledtext.ScrolledText(frame, wrap="word",
                                        font=("Consolas", 10), height=12)
        txt.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.text_widgets.append(txt)
        self.tabs["Тесты"] = txt

    def _build_monitor_tab(self, frame):
        pad = ttk.Frame(frame, padding=15)
        pad.pack(fill="both", expand=True)

        self.mon_vars = {}
        rows = [
            ("CPU",  "cpu"),
            ("RAM",  "ram"),
            ("Disk", "disk"),
            ("Net",  "net"),
        ]
        for i, (label, key) in enumerate(rows):
            ttk.Label(pad, text=label, width=8,
                      font=("Segoe UI", 11, "bold")).grid(row=i, column=0,
                                                          sticky="w", pady=10)
            pb = ttk.Progressbar(pad, length=500, mode="determinate", maximum=100)
            pb.grid(row=i, column=1, sticky="we", padx=8, pady=10)
            var = tk.StringVar(value="—")
            self.mon_vars[key + "_bar"] = pb
            self.mon_vars[key + "_var"] = var
            ttk.Label(pad, textvariable=var, width=32,
                      font=("Consolas", 10)).grid(row=i, column=2, sticky="w")

        pad.columnconfigure(1, weight=1)

        ttk.Label(pad, text=("Обновление раз в секунду."
                             + ("" if HAS_PSUTIL else
                                "\n⚠ Установите psutil: pip install psutil")),
                  foreground="gray").grid(row=len(rows), column=0,
                                          columnspan=3, pady=(20, 0), sticky="w")

        self._start_monitor()

    def _select_tab(self, name):
        for i in range(self.nb.index("end")):
            if self.nb.tab(i, "text") == name:
                self.nb.select(i)
                return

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
            self._disk0 = None
            self._net0 = None
        self._monitor_tick()

    def _monitor_tick(self):
        if not HAS_PSUTIL:
            return
        try:
            cpu = psutil.cpu_percent(interval=None)
            self.mon_vars["cpu_bar"]["value"] = cpu
            self.mon_vars["cpu_var"].set(
                f"{cpu:5.1f} %   ({psutil.cpu_count()} потоков)")

            vm = psutil.virtual_memory()
            self.mon_vars["ram_bar"]["value"] = vm.percent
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
                    self.mon_vars["disk_bar"]["value"] = min(100, (dr + dw))
                    self.mon_vars["disk_var"].set(
                        f"R {dr:6.1f} MB/s  W {dw:6.1f} MB/s")
                if self._net0 and n:
                    sr = (n.bytes_recv - self._net0.bytes_recv) / dt / 1e6
                    st = (n.bytes_sent - self._net0.bytes_sent) / dt / 1e6
                    self.mon_vars["net_bar"]["value"] = min(100, (sr + st))
                    self.mon_vars["net_var"].set(
                        f"↓ {sr:6.2f}  ↑ {st:6.2f} MB/s")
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
                    "sys":  data[0],
                    "cpu":  data[1],
                    "ram":  data[2],
                    "os":   data[3],
                    "mb":   data[4] if len(data) > 4 else "",
                }
                txt = (f"{self._summary_data['sys']}\n"
                       f"{self._summary_data['cpu']} • "
                       f"{self._summary_data['ram']} RAM\n"
                       f"{self._summary_data['os']}")
                self.after(0, lambda: self.lbl_summary.config(text=txt))
                self.after(0, self._write_summary_tab)
        threading.Thread(target=worker, daemon=True).start()

    def _write_summary_tab(self):
        lines = [
            "=== СВОДКА О СИСТЕМЕ ===",
            "",
            f"Устройство : {self._summary_data.get('sys','—')}",
            f"Материнка  : {self._summary_data.get('mb','—')}",
            f"Процессор  : {self._summary_data.get('cpu','—')}",
            f"Память     : {self._summary_data.get('ram','—')}",
            f"ОС         : {self._summary_data.get('os','—')}",
            "",
            "--- Быстрые ссылки на драйверы ---",
        ]
        vendor = self._detect_vendor(self._summary_data.get("sys", ""))
        lines.extend(vendor["links"])
        self._write("Сводка", "\n".join(lines))

    def _detect_vendor(self, sys_line):
        s = sys_line.lower()
        if "hp" in s or "victus" in s or "omen" in s or "pavilion" in s:
            return {"name": "HP", "links": [
                "HP: https://support.hp.com/drivers",
                "  → введите модель ноутбука (напр. 15-fa0xxx)",
            ]}
        if "lenovo" in s or "thinkpad" in s or "ideapad" in s or "legion" in s:
            return {"name": "Lenovo", "links": [
                "Lenovo: https://pcsupport.lenovo.com/",
            ]}
        if "dell" in s or "xps" in s or "latitude" in s or "inspiron" in s:
            return {"name": "Dell", "links": [
                "Dell: https://www.dell.com/support/home",
            ]}
        if "asus" in s or "rog" in s or "tuf" in s or "zenbook" in s:
            return {"name": "ASUS", "links": [
                "ASUS: https://www.asus.com/support/",
            ]}
        if "acer" in s or "predator" in s or "nitro" in s:
            return {"name": "Acer", "links": [
                "Acer: https://www.acer.com/support",
            ]}
        if "msi" in s or "micro-star" in s:
            return {"name": "MSI", "links": [
                "MSI: https://www.msi.com/support",
            ]}
        return {"name": "Unknown", "links": [
            "Производитель не распознан — ищите драйверы на сайте вендора ПК."]}

    def refresh_hardware(self):
        self._set_status("Чтение данных...", "orange")

        def worker():
            cmds = [
                ("Материнка",   PS_MB),
                ("Процессор",   PS_CPU),
                ("Память",      PS_RAM),
                ("Видеокарта",  PS_GPU),
                ("Диски",       PS_DISKS),
                ("Сеть",        PS_NET),
                ("USB",         PS_USB),
                ("PCI",         PS_PCI),
                ("Драйверы",    PS_DRIVERS),
            ]
            for name, cmd in cmds:
                data = run_ps(cmd)
                self.after(0, lambda n=name, d=data: self._write(n, d))
            self.after(0, lambda: self._set_status("Готово", "green"))

        threading.Thread(target=worker, daemon=True).start()

    def refresh_usb(self):
        self._set_status("Обновление USB...", "orange")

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
            self.after(0, lambda: self._set_status("USB обновлено", "green"))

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
                msg = (f"Запись : {w:7.1f} MB/s\n"
                       f"Чтение : {r:7.1f} MB/s\n")
                self.after(0, lambda m=msg: self._append("Тесты", m))
            except Exception as e:
                self.after(0, lambda err=e: self._append("Тесты",
                                                          f"Ошибка: {err}\n"))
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
            self.after(0, lambda: self._append(
                "Тесты", f"Выполняю {n:,} итераций...\n"))
            t0 = time.time()
            s = 0
            for i in range(n):
                s += (i * i) % 7
            t1 = time.time()
            dt = t1 - t0
            mops = n / dt / 1e6
            msg = (f"Время   : {dt:6.2f} сек\n"
                   f"Скорость: {mops:6.1f} млн итераций/сек\n"
                   f"(результат проверки: {s})\n"
                   f"Ориентир: i5-12450H ≈ 25–40 Mops, "
                   f"Ryzen 5 5600 ≈ 30–45 Mops\n")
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
                r = run_ps(
                    f"Test-Connection -Count 2 -Quiet -ComputerName {gw}",
                    timeout=20).strip()
                ok = r.lower().startswith("true")
                results.append(f"Шлюз {gw:15s} : {'OK' if ok else 'НЕ ОТВЕЧАЕТ'}")

            r = run_ps("Test-Connection -Count 2 -Quiet -ComputerName 8.8.8.8",
                       timeout=20).strip()
            ok = r.lower().startswith("true")
            results.append(f"Пинг 8.8.8.8     : {'OK' if ok else 'НЕ ОТВЕЧАЕТ'}")

            r = run_ps(
                "(Resolve-DnsName google.com -EA SilentlyContinue | "
                "Select-Object -First 1).IPAddress", timeout=20).strip()
            results.append(f"DNS google.com   : "
                           f"{r if r else 'НЕ РАЗРЕШАЕТСЯ'}")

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
            results.append("")
            results.append("Активные адаптеры:")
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
            filetypes=[("HTML", "*.html"), ("Все файлы", "*.*")],
        )
        if not fn:
            return
        try:
            parts = [
                "<!DOCTYPE html><html><head><meta charset='utf-8'>",
                f"<title>{APP_TITLE} — {datetime.now():%Y-%m-%d %H:%M}</title>",
                "<style>body{font-family:Consolas,monospace;"
                "background:#f7f7f7;padding:20px;}",
                "h2{color:#0050a0;border-bottom:1px solid #ccc;"
                "padding-bottom:4px;}",
                "pre{background:#fff;border:1px solid #ddd;padding:10px;"
                "border-radius:6px;white-space:pre-wrap;}</style></head><body>",
                f"<h1>{APP_TITLE}</h1>",
                f"<p>Сгенерировано: {datetime.now():%Y-%m-%d %H:%M:%S}</p>",
            ]
            for name, widget in self.tabs.items():
                if not hasattr(widget, "get"):
                    continue
                content = widget.get("1.0", "end").rstrip()
                if not content:
                    continue
                safe = (content.replace("&", "&amp;")
                                .replace("<", "&lt;")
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
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def _apply_theme(self):
        if self.dark_mode:
            bg, fg = "#1e1e1e", "#e6e6e6"
            entry_bg, sel_bg = "#252526", "#264f78"
            btn_bg, btn_fg = "#3a3a3a", "#ffffff"
            header_fg = "#7fbfff"
        else:
            bg, fg = "#f0f0f0", "#000000"
            entry_bg, sel_bg = "#ffffff", "#cce4ff"
            btn_bg, btn_fg = "#e1e1e1", "#000000"
            header_fg = "#0050a0"

        self.configure(bg=bg)

        s = self.style
        s.configure("TFrame", background=bg)
        s.configure("TLabel", background=bg, foreground=fg)
        s.configure("TButton", background=btn_bg, foreground=btn_fg)
        s.configure("TNotebook", background=bg, borderwidth=0)
        s.configure("TNotebook.Tab", background=btn_bg, foreground=btn_fg,
                    padding=(10, 5))
        s.map("TNotebook.Tab",
              background=[("selected", entry_bg)],
              foreground=[("selected", header_fg)])
        s.configure("Summary.TLabel", background=bg, foreground=header_fg,
                    font=("Segoe UI", 11, "bold"))
        s.configure("Horizontal.TProgressbar",
                    background="#4a90e2", troughcolor=entry_bg)

        for w in self.text_widgets:
            try:
                w.configure(bg=entry_bg, fg=fg, insertbackground=fg,
                            selectbackground=sel_bg,
                            highlightbackground=bg)
            except tk.TclError:
                pass

    # ---------------- Трей ----------------

    def minimize_to_tray(self):
        if not HAS_TRAY:
            messagebox.showinfo(APP_TITLE,
                                "Установите pystray и Pillow:\n"
                                "pip install pystray Pillow")
            return
        if self.tray is None:
            self._create_tray()
        self.withdraw()

    def _create_tray(self):
        img = Image.new("RGB", (64, 64), (30, 30, 30))
        d = ImageDraw.Draw(img)
        d.rectangle([6, 6, 57, 57], outline=(100, 180, 255), width=4)
        d.rectangle([20, 20, 43, 43], outline=(100, 180, 255), width=3)
        menu = pystray.Menu(
            pystray.MenuItem("Показать", self._tray_show, default=True),
            pystray.MenuItem("Выход", self._tray_quit),
        )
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

    # ---------------- Утилиты ----------------

    def _write(self, tab, text):
        w = self.tabs.get(tab)
        if not w or not hasattr(w, "config"):
            return
        w.config(state="normal")
        w.delete("1.0", "end")
        w.insert("1.0", text)
        w.config(state="disabled")

    def _append(self, tab, text):
        w = self.tabs.get(tab)
        if not w:
            return
        w.config(state="normal")
        w.insert("end", text)
        w.see("end")
        w.config(state="disabled")

    def _set_status(self, text, color="gray"):
        self.status.config(text=text, foreground=color)


# ============================================================
if __name__ == "__main__":
    App().mainloop()