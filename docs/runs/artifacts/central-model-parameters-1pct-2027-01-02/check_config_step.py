"""Generate and adapt a config with the built jar, without and with the options Python passes."""
import subprocess, sys, tempfile
from pathlib import Path
from braunschweig.matsim import config_modules
from braunschweig.matsim.simulation import model_parameters as M
java, jar = sys.argv[1:3]
d = Path(tempfile.mkdtemp())
def run(cls, *a): subprocess.run([java, "-Xmx1G", "-Dmatsim.useLocalDtds=true", "-cp", jar, cls, *a], check=True, cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
run("org.eqasim.core.scenario.config.RunGenerateConfig", "--sample-size", "0.01", "--threads", "4", "--prefix", "x_", "--random-seed", "1234", "--output-path", "g.xml")
p = M.load("configs/model_parameters.yml"); other = d / "v.yml"
other.write_text((M.REPOSITORY / "configs/model_parameters.yml").read_text(encoding="utf-8").replace("walk_speed_km_h: {value: 4.5", "walk_speed_km_h: {value: 5.0").replace("replanning_share: {value: 0.05", "replanning_share: {value: 0.1"), encoding="utf-8")
q = M.load(str(other))
for name, args in (("plain", []), ("same", M.adapt_arguments(p)), ("other", M.adapt_arguments(q))):
    run("org.eqasim.braunschweig.scenario.RunAdaptPassengerAvailabilityConfig", "--input-path", "g.xml", "--output-path", name + ".xml", "--prefix", "x_", *args)
print("production file gives the same config:", (d/"plain.xml").read_bytes() == (d/"same.xml").read_bytes())
print("changed config differs in lines:", sum(a != b for a, b in zip((d/"plain.xml").read_text().splitlines(), (d/"other.xml").read_text().splitlines())))
M.apply(d/"same.xml", "x_", p); M.apply(d/"other.xml", "o_", q); print("both files accepted")
try: M.apply(d/"plain.xml", "p_", q); print("NOT refused")
except RuntimeError as e: print("refused:", str(e)[-260:])
