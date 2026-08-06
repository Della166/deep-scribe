"""自动修复 nvidia CUDA DLL 路径（cublas/cudnn/nvrtc from pip packages）。"""
import os
import site
from pathlib import Path


def setup_nvidia_dlls() -> list[str]:
    """将 nvidia pip 包中的 DLL 路径加入 PATH，返回已添加的路径列表。"""
    added = []
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        base = Path(sp) / "nvidia"
        if not base.exists():
            continue
        for lib_dir in sorted(base.iterdir()):
            bin_dir = lib_dir / "bin"
            if bin_dir.exists() and any(bin_dir.glob("*.dll")):
                p = str(bin_dir)
                if p not in os.environ.get("PATH", ""):
                    os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
                    added.append(p)
    return added
