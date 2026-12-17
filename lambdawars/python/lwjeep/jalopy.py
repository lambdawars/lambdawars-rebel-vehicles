# Rebel Jalopy: the Episode Two muscle car as an unarmed transport. Built on the jeep (jeep.py), which gives it the
# driver, leaning body, car-like driving and passengers. Python 3.4 - no f-strings.
#
# Under direct control, shift also unloads.
#
# The model is not part of Lambda Wars. tools/get_jalopy.py copies it from your own Half-Life 2.
from srcbase import *
from entities import entity
from core.units import UnitBaseVehicle

from lwjeep.jeep import UnitLWJeep, LWJeepInfo, LWJeepAnimState

SEATS = 4
FULL_SPEED = 500.0


class LWJalopyAnimState(LWJeepAnimState):
    def OnNewModel(self):
        # The visible wheels belong to the copy in visual.py. The game's own wheel code still reads these, and
        # crashes if they are never set.
        outer = self.outer
        header = outer.GetModelPtr()
        for part, pose in (('steer', 'vehicle_steer'), ('flspin', 'vehicle_wheel_fl_spin'),
                           ('frspin', 'vehicle_wheel_fr_spin'), ('rlspin', 'vehicle_wheel_rl_spin'),
                           ('rrspin', 'vehicle_wheel_rr_spin')):
            setattr(self, 'vehicle' + part, outer.LookupPoseParameter(header, pose))
        for part in ('flheight', 'frheight', 'rlheight', 'rrheight'):
            setattr(self, 'vehicle' + part, -1)
        self.jeepgunspin = self.jeepgunyaw = self.jeepgunpitch = -1


@entity('unit_lw_jalopy', networked=True)
class UnitLWJalopy(UnitLWJeep):
    AnimStateClass = LWJalopyAnimState
    visual_style = 'jalopy'
    seat_count = SEATS

    full_speed = FULL_SPEED
    creep_speed = 0.0               # no gun to bring round

    def PostOnNewModel(self):
        # Skips the stock vehicle step that measures the wheels.
        super(UnitBaseVehicle, self).PostOnNewModel()

    # ---- no weapon -----------------------------------------------------------------------------------
    def UpdateGunPose(self):
        pass

    if isserver:
        def UpdateGunAim(self):
            pass

        def CanRangeAttack(self, target):
            return False

        def StartRangeAttack(self, enemy=None):
            return False

        def ControlWeapons(self, buttons):
            pass

    def OnButtonsChanged(self, buttons, buttonschanged):
        if isserver and buttonschanged & IN_SPEED and buttons & IN_SPEED:
            self.UnGarrisonAll()


class LWJalopyInfo(LWJeepInfo):
    name = 'unit_lw_jalopy'
    cls_name = 'unit_lw_jalopy'
    displayname = 'Rebel Jalopy'
    description = 'Unarmed transport for %d rebels, who fire from it. Right click it with rebels selected to board.' % SEATS
    modelname = 'models/vehicle.mdl'
    health = 450
    maxspeed = int(FULL_SPEED)
    population = 2
    abilities = {
        0: 'lwvehicle_unload',
        9: 'holdposition',
        10: 'patrol',
    }
    attacks = []
