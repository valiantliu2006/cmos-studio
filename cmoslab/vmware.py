"""VMware Workstation 通道：用 vmrun 让虚拟机里的普通用户执行脚本、传文件。

约定（来自用户的注意事项）：
* 只用普通账号登录（配置里的 ``user``），绝不使用 root；
* 只在 ``guest_dir``（默认 /home/<user>/lab/cmoslab）下读写，不改虚拟机里已有的文件；
* 不会自动关机。虚拟机没开时可以按需无界面启动（``nogui``）。

账号密码只放在 ``config/cadence.local.json``（已被 .gitignore 忽略）里，查找顺序：
环境变量 ``CMOSLAB_CONFIG`` → 插件数据目录 → 工作区的 config/ → 插件目录的 config/。
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

DEFAULTS = {
    "vmrun": r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe",
    "vmx_glob": r"C:\CadenceVM\*\*.vmx",
    "vmx": None,
    "user": "your_vm_user",
    "password": None,
    "guest_dir": "/home/<user>/lab/cmoslab",
    "env": ". /opt/bashrc >/dev/null 2>&1",
    "model_lib": "/opt/SMIC18_2017/models/spectre/ms018_enhanced_v1p11_spe.lib",
    "model_sections": ["tt", "bjt_tt", "dio_tt", "res_tt", "mim_tt", "var_tt"],
    "nmos": "n18",
    "pmos": "p18",
    "lmin": 0.18e-6,
    "vdd": 1.8,
    "timeout": 900.0,
    "gui_display": ":0",
    "gui_xauthority": None,
}


class VmError(RuntimeError):
    """vmrun 调用失败，或虚拟机通道没有配置。"""


def config_paths() -> list:
    out = []
    if os.environ.get("CMOSLAB_CONFIG"):
        out.append(os.environ["CMOSLAB_CONFIG"])
    if os.environ.get("ZCODE_PLUGIN_DATA"):
        out.append(os.path.join(os.environ["ZCODE_PLUGIN_DATA"], "cadence.local.json"))
    ws = os.environ.get("ZCODE_PROJECT_DIR") or os.getcwd()
    out += [os.path.join(ws, "config", "cadence.local.json")]
    out.append(str(Path(__file__).resolve().parent.parent / "config" / "cadence.local.json"))
    return out


def load_config(path=None) -> dict:
    """读连接配置。找不到文件时返回默认值（没有密码），``_path`` 指向找到的文件或 None。"""
    cfg = dict(DEFAULTS)
    found = None
    for p in ([path] if path else config_paths()):
        if p and os.path.isfile(p):
            found = p
            break
    if found:
        with open(found, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    cfg["_path"] = found
    return cfg


def status_text() -> str:
    """一句话说明通道是否配置好、虚拟机是否在运行（不泄露密码）。"""
    try:
        vm = Vmware()
    except VmError as ex:
        return str(ex)
    try:
        running = vm.is_running()
    except Exception as ex:                                # noqa: BLE001
        return f"vmrun 无法执行：{ex}"
    tools = vm.tools_state() if running else "（未开机）"
    return (f"已配置：配置文件 {vm.cfg['_path']}，虚拟机 {'运行中' if running else '未开机'}，"
            f"VMware Tools 状态 {tools}，客户机目录 {vm.cfg['guest_dir']}，账号 {vm.cfg['user']}")


class Vmware:
    """vmrun 的薄封装。所有客户机命令都以配置里的普通用户执行。"""

    def __init__(self, config=None):
        self.cfg = load_config() if config in (None, "auto") else {**DEFAULTS, **(config or {})}
        self._booted = False
        self._dirs: set = set()
        if not self.cfg.get("password"):
            raise VmError("没有配置虚拟机账号：请在 config/cadence.local.json 里写 user、password、vmx"
                          "（这个文件被 .gitignore 忽略，不要把密码写进对话或文档）")

    # ---------------------------------------------------------------- 基础
    @property
    def vmx(self) -> str:
        v = self.cfg.get("vmx")
        if v and os.path.isfile(v):
            return v
        hits = glob.glob(self.cfg.get("vmx_glob") or "")
        if not hits:
            raise VmError("找不到 .vmx：请在 config/cadence.local.json 里写 vmx 的完整路径")
        self.cfg["vmx"] = hits[0]
        return hits[0]

    @property
    def guest_dir(self) -> str:
        return self.cfg["guest_dir"].rstrip("/")

    def vmrun(self, *args, timeout: float | None = None, check: bool = True) -> tuple[int, str]:
        cmd = [self.cfg["vmrun"], "-T", "ws", "-gu", self.cfg["user"], "-gp", self.cfg["password"]] + [str(a) for a in args]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout or float(self.cfg.get("timeout", 900)))
        except FileNotFoundError:
            raise VmError(f"找不到 vmrun：{self.cfg['vmrun']}（请安装 VMware Workstation 或在配置里改 vmrun 路径）") from None
        except subprocess.TimeoutExpired:
            raise VmError(f"vmrun {' '.join(str(a) for a in args[:1])} 超时（{timeout or self.cfg.get('timeout')} s）") from None
        out = (r.stdout or "") + (r.stderr or "")
        if check and r.returncode != 0:
            raise VmError(f"vmrun {args[0]} 失败（返回 {r.returncode}）：{out.strip()[:400]}")
        return r.returncode, out

    def list_running(self) -> list:
        rc, out = self.vmrun("list")
        return [ln.strip() for ln in out.splitlines() if ln.strip().lower().endswith(".vmx")]

    def is_running(self) -> bool:
        try:
            return os.path.normcase(self.vmx) in [os.path.normcase(p) for p in self.list_running()]
        except VmError:
            return False

    def tools_state(self) -> str:
        try:
            _, out = self.vmrun("checkToolsState", self.vmx)
            return out.strip() or "unknown"
        except VmError as ex:
            return f"未知（{ex}）"

    def ensure_running(self, auto_start: bool = True, wait: float = 420.0) -> str:
        """虚拟机没开就无界面启动，等 VMware Tools 就绪。返回说明文字。"""
        if self.is_running():
            st = self.tools_state()
            if "running" in st.lower():
                return "虚拟机已在运行"
            if self._booted or self._probe():              # 无界面启动时 Tools 可能只报 installed，但命令能跑
                self._booted = True
                return f"虚拟机已在运行（VMware Tools 状态 {st}，命令可以执行）"
            t0 = time.time()
            while time.time() - t0 < wait:
                time.sleep(5.0)
                st = self.tools_state()
                if "running" in st.lower():
                    return f"等待 VMware Tools 就绪用了 {time.time() - t0:.0f} s"
            raise VmError(f"虚拟机在运行，但 VMware Tools 没就绪（{st}）：请手动在虚拟机里登录一次")
        if not auto_start:
            raise VmError("虚拟机没有开机")
        self.vmrun("start", self.vmx, "nogui", timeout=300)
        t0 = time.time()
        while time.time() - t0 < wait:
            time.sleep(5.0)
            if self.tools_state().lower().startswith("running"):
                return f"已无界面启动虚拟机，{time.time() - t0:.0f} s 后就绪"
        raise VmError(f"虚拟机启动后 {wait:.0f} s 内 VMware Tools 仍未就绪")

    # ---------------------------------------------------------------- 文件
    def _probe(self) -> bool:
        """客户机里能不能执行命令。"""
        try:
            rc, _ = self.shell("echo ok", _bootstrap=True)
            return rc == 0
        except VmError:
            return False

    def copy_to(self, host_path: str, guest_path: str) -> None:
        self.vmrun("CopyFileFromHostToGuest", self.vmx, os.path.abspath(host_path), guest_path)

    def copy_from(self, guest_path: str, host_path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(host_path)) or ".", exist_ok=True)
        if os.path.exists(host_path):
            os.remove(host_path)
        self.vmrun("CopyFileFromGuestToHost", self.vmx, guest_path, os.path.abspath(host_path))

    def _bootstrap(self, script: str) -> None:
        """第一个脚本放 /tmp（客户机目录可能还不存在），用来建目录。"""
        tmp = Path(tempfile.gettempdir()) / f"cmoslab_boot_{uuid.uuid4().hex[:8]}.sh"
        tmp.write_text(script.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
        guest = f"/tmp/{tmp.name}"
        try:
            self.copy_to(str(tmp), guest)
            self.vmrun("runProgramInGuest", self.vmx, "/bin/sh", guest)
        finally:
            tmp.unlink(missing_ok=True)

    def shell(self, body: str, *, workdir: str | None = None, timeout: float | None = None,
              _bootstrap: bool = False) -> tuple[int, str]:
        """在客户机里执行一段 shell（以配置的用户），返回 (脚本的返回码, 全部输出)。

        先加载 Cadence 环境（配置里的 ``env``），默认在 ``guest_dir`` 里执行。输出写到客户机的日志文件再拷回来。
        """
        if _bootstrap or not self._booted:
            self._bootstrap(f'mkdir -p "{self.guest_dir}" 2>/dev/null; true\n')
            self._booted = True
        tag = uuid.uuid4().hex[:10]
        g_sh = f"{self.guest_dir}/_run_{tag}.sh"
        g_log = f"{self.guest_dir}/_run_{tag}.log"
        wd = workdir or self.guest_dir
        text = ("#!/bin/sh\n" + (self.cfg.get("env") or "") + "\n"
                "rm -f /tmp/cmoslab_*.tgz /tmp/cmoslab_boot_*.sh 2>/dev/null\n"
                f'find "{self.guest_dir}" -maxdepth 1 -name "_run_*" -mmin +10 -delete 2>/dev/null\n'
                f'exec > "{g_log}" 2>&1\n'
                f'cd "{wd}" || {{ echo "进不了目录 {wd}"; echo "__CMOSLAB_RC__=1"; exit 1; }}\n'
                "main() {\n" + body.replace("\r\n", "\n") + "\n}\n"
                'main\necho "__CMOSLAB_RC__=$?"\n')
        tmp = Path(tempfile.gettempdir()) / f"cmoslab_run_{tag}.sh"
        host_log = Path(tempfile.gettempdir()) / f"cmoslab_run_{tag}.log"
        tmp.write_text(text, encoding="utf-8", newline="\n")
        try:
            self.copy_to(str(tmp), g_sh)
            self.vmrun("runProgramInGuest", self.vmx, "/bin/sh", g_sh, timeout=timeout)
            self.copy_from(g_log, str(host_log))
            log = host_log.read_text(encoding="utf-8", errors="replace")
        finally:
            tmp.unlink(missing_ok=True)
            host_log.unlink(missing_ok=True)
        m = re.search(r"__CMOSLAB_RC__=(\d+)", log)
        rc = int(m.group(1)) if m else 1
        log = re.sub(r"\n?__CMOSLAB_RC__=\d+\n?", "\n", log).strip("\n")
        return rc, log

    def push_text(self, name: str, text: str, guest_dir: str | None = None) -> str:
        """把一段文本写成客户机目录里的文件（子目录不存在就先建），返回客户机路径。"""
        g = f"{(guest_dir or self.guest_dir).rstrip('/')}/{name}"
        d = g.rsplit("/", 1)[0] if "/" in name else ""
        if d and d not in self._dirs:
            self.shell(f'mkdir -p "{d}"', _bootstrap=True)
            self._dirs.add(d)
        tmp = Path(tempfile.gettempdir()) / f"cmoslab_push_{uuid.uuid4().hex[:8]}"
        tmp.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
        try:
            self.copy_to(str(tmp), g)
        finally:
            tmp.unlink(missing_ok=True)
        return g

    def pull_dir(self, guest_dir: str, host_dir: str) -> str:
        """把客户机的一个目录整体打包取回来（tar.gz 经 /tmp 中转），解到 host_dir。"""
        tag = uuid.uuid4().hex[:8]
        rc, log = self.shell(f'cd "{guest_dir}" || return 1\nrm -f /tmp/cmoslab_{tag}.tgz\ntar czf /tmp/cmoslab_{tag}.tgz . && echo OK\n',
                             workdir="/tmp")
        if rc != 0 or "OK" not in log:
            raise VmError(f"客户机打包失败：{log[-300:]}")
        tgz = os.path.join(tempfile.gettempdir(), f"cmoslab_{tag}.tgz")
        try:
            self.copy_from(f"/tmp/cmoslab_{tag}.tgz", tgz)
            if os.path.isdir(host_dir):
                shutil.rmtree(host_dir)
            os.makedirs(host_dir)
            subprocess.run(["tar", "-xzf", tgz, "-C", host_dir], check=True,
                           capture_output=True)
        finally:
            if os.path.exists(tgz):
                os.remove(tgz)
        return host_dir
