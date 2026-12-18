"""Build the pinned MATSim Berlin network-model JAR with JDK 25.

Run from the repository root with ``python -m scripts.build_berlin_network_model
--classpath MATSim_CLASSPATH --output output/berlin-network-params.jar``. Use
the MATSim application JAR and its dependencies as the classpath. The output
contains only the seven Berlin classes, so keep the MATSim JARs on the runtime
classpath as well. Use ``--source-dir`` to build offline from the seven exact
upstream files. All sources are checked against their pinned SHA-256 digests.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

import requests

from braunschweig.matsim.scenario.sumo_params import BERLIN_REFERENCE_REVISION

_PACKAGE = "org/matsim/prepare/network"
_BASE_URL = (f"https://raw.githubusercontent.com/matsim-scenarios/matsim-berlin/{BERLIN_REFERENCE_REVISION}"
             f"/src/main/java/{_PACKAGE}")
_SOURCES = {
    "BerlinNetworkParams": "04b8a5a4591c3c89a34503a72695305cebb433d5dd0fe1f92d3e2063f9575571",
    "BerlinNetworkParams_capacity_priority": "3b0e979dbb90bf88be285fa85f1d94e6781d44b0e1558ba998d0ea2bc79d4ba2",
    "BerlinNetworkParams_capacity_right_before_left": "8e4fb2934ca70ce710bb5f18ba85789e867c783dbdd8862281a0891a88a26956",
    "BerlinNetworkParams_capacity_traffic_light": "07a1cb121991348e3328cf43c7a65e32fbe839553fdc77cbb3e36008b2fd2645",
    "BerlinNetworkParams_speedRelative_priority": "4f9cc93add37ff9b0977b98e736369608dadc5939d1b14084fcb63888e868dbf",
    "BerlinNetworkParams_speedRelative_right_before_left": "753e9899137478e30d042b6b87ff39bda35f4bf1c066374568f9aa907d074c28",
    "BerlinNetworkParams_speedRelative_traffic_light": "203a0f0ebf122fdcd5c9defcae215967a5e435e2ede432d03ec8c35f54b1f55d",
}


def build(output: Path, classpath: str, javac: str, source_dir: Path | None) -> None:
    if not classpath.strip():
        raise ValueError("A MATSim compile classpath is required")
    if output.suffix != ".jar":
        raise ValueError("The Berlin model output must have a .jar extension")
    if shutil.which(javac) is None:
        raise FileNotFoundError(f"JDK 25 javac not found: {javac}")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="berlin-model-", dir=output.parent) as temp:
        work = Path(temp)
        sources = []
        with requests.Session() as session:
            for name, expected in _SOURCES.items():
                target = work / f"{name}.java"
                if source_dir is None:
                    with session.get(f"{_BASE_URL}/{target.name}", timeout=30) as response:
                        response.raise_for_status()
                        data = response.content
                else:
                    data = (source_dir / target.name).read_bytes()
                actual = hashlib.sha256(data).hexdigest()
                if actual != expected:
                    raise ValueError(f"SHA-256 mismatch for {target.name} at {BERLIN_REFERENCE_REVISION}: {actual}")
                target.write_bytes(data)
                sources.append(target)

        classes = work / "classes"
        subprocess.run([javac, "--release", "25", "-encoding", "UTF-8", "-g:none", "-proc:none",
                        "-classpath", classpath, "-d", str(classes), *map(str, sources)], check=True)
        archive = work / output.name
        # Stable member order and timestamps for reproducibility with the same JDK.
        with ZipFile(archive, "w") as jar:
            jar.writestr(ZipInfo("META-INF/MANIFEST.MF"), f"Manifest-Version: 1.0\r\n"
                         f"Berlin-Source-Revision: {BERLIN_REFERENCE_REVISION}\r\n\r\n")
            for name in sorted(_SOURCES):
                member = f"{_PACKAGE}/{name}.class"
                jar.writestr(ZipInfo(member), (classes / member).read_bytes())
        archive.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classpath", required=True, help=f"MATSim classpath separated by {os.pathsep!r}")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--javac", default="javac", help="JDK 25 compiler (defaults to javac on PATH)")
    parser.add_argument("--source-dir", type=Path, help="directory of pinned Java sources for offline build")
    args = parser.parse_args()
    try:
        build(args.output, args.classpath, args.javac, args.source_dir)
    except (OSError, ValueError, requests.RequestException, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Berlin model build failed: {error}\n")
    print(f"Built {args.output.resolve()} from MATSim Berlin {BERLIN_REFERENCE_REVISION}")


if __name__ == "__main__":
    main()
