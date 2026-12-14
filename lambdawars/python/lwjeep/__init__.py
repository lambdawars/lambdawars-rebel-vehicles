# Rebel vehicles: jeep and airboat (Python 3.4, no f-strings). Loaded by python/autorun_once/lwjeep_load.py.
# To remove it, delete this folder and that loader file.
from gamemgr import RegisterGamePackage

RegisterGamePackage(
    name=__name__,
    dependencies=['core', 'wars_game'],
    modules=[
        'jeep',
        'airboat',
    ],
)
