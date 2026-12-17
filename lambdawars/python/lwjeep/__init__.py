# Rebel vehicles: jeep, airboat and jalopy (Python 3.4, no f-strings). Loaded by python/autorun_once/lwjeep_load.py.
# To remove it, delete this folder and that loader file.
import os

from gamemgr import RegisterGamePackage

modules = [
    'jeep',
    'airboat',
]
# The jalopy needs a model Lambda Wars does not include, see jalopy.py.
if os.path.exists(os.path.join(os.path.dirname(__file__), '..', '..', 'models', 'vehicle.mdl')):
    modules.append('jalopy')

RegisterGamePackage(
    name=__name__,
    dependencies=['core', 'wars_game'],
    modules=modules,
)
