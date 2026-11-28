from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRET_VF = str(ROOT / 'cache' / 'PretendardVariable.ttf')
WORK = str(ROOT)
PREP = str(ROOT / 'build' / 'prep')
AXIS_LIMITS = {"wght": (45, 400, 930), "ROND": (0, 0, 100)}
WEIGHTS = list(AXIS_LIMITS["wght"])
RONDS = [0, 50, 100]
