"""Two configs beside a prepared scenario that name the central file (B) or a variant with another car constant (C)."""
import shutil, sys
from pathlib import Path
from braunschweig.matsim.simulation import model_parameters as M
folder, prefix = Path(sys.argv[1]), sys.argv[2]
source = folder / f"{prefix}config_initial_mode_choice.xml"
text = (M.REPOSITORY / "configs/model_parameters.yml").read_text(encoding="utf-8")
variant = folder / "variant.yml"
variant.write_text(text.replace("car.alpha_u: {value: 0.4,", "car.alpha_u: {value: 0.0,"), encoding="utf-8")
assert variant.read_text(encoding="utf-8") != text
for name, path in (("B", "configs/model_parameters.yml"), ("C", str(variant))):
    config = shutil.copy(source, folder / f"config_{name}.xml")
    print(M.apply(config, f"{name}_", M.load(path)))
