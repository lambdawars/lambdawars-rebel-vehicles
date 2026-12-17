# Rebel Airboat: a fan boat that swivels, reverses and slides like Half-Life 2's, with a rapid pulse cannon. Built on the jeep (jeep.py), which
# gives it the driver, leaning body, ramped driving and turning cannon. Python 3.4 - no f-strings.
#
# Direct control: W/S = thrust forward/back, A/D = swivel (also when stopped), mouse = aim, left mouse = fire.
# No abilities yet.
import math

from srcbase import *
from vmath import Vector, QAngle
from entities import entity
from core.units import UnitBaseVehicle

from lwjeep.jeep import UnitLWJeep, LWJeepInfo, LWJeepAnimState, Limit

if isserver:
    from utils import UTIL_Tracer, TRACER_DONT_USE_ATTACHMENT, UTIL_TraceLine, trace_t
    from te import CEffectData, DispatchEffect

# ---- tuning -------------------------------------------------------------------------------------
PULSE_RANGE = 750.0
PULSE_DAMAGE = 8.0
PULSE_INTERVAL = 0.15
SLIDE = 1.8                 # how fast its travel catches up with its nose: lower = more drifting
SLIDE_NEAR = 6.0            # ...more grip close to the destination, so it does not sail past
NEAR_DISTANCE = 220.0

# The model's cannon does not turn evenly: (pose value, degrees left of straight ahead), measured in game.
GUN_POSES = ((-165.0, -165.0), (-140.0, -137.0), (-120.0, -107.0), (-100.0, -74.0), (-80.0, -42.0),
             (-60.0, -16.0), (-40.0, 3.0), (-20.0, 15.0), (0.0, 28.0), (20.0, 41.0), (40.0, 53.0),
             (60.0, 66.0), (75.0, 75.0))
SOUNDS = ('weapons/airboat/airboat_gun_energy1.wav', 'weapons/airboat/airboat_gun_energy2.wav')


def PoseForYaw(yaw):
    if yaw <= GUN_POSES[0][1]:
        return GUN_POSES[0][0]
    for (pose0, yaw0), (pose1, yaw1) in zip(GUN_POSES, GUN_POSES[1:]):
        if yaw <= yaw1:
            return pose0 + (pose1 - pose0) * (yaw - yaw0) / (yaw1 - yaw0)
    return GUN_POSES[-1][0]


class LWAirboatAnimState(LWJeepAnimState):
    def OnNewModel(self):
        # No wheels here. The game's wheel code still reads these, and crashes if they are never set.
        for part in ('steer', 'flspin', 'frspin', 'rlspin', 'rrspin', 'flheight', 'frheight', 'rlheight', 'rrheight'):
            setattr(self, 'vehicle' + part, -1)
        self.jeepgunspin = -1
        outer = self.outer
        header = outer.GetModelPtr()
        self.jeepgunyaw = outer.LookupPoseParameter(header, 'vehicle_weapon_yaw')
        self.jeepgunpitch = outer.LookupPoseParameter(header, 'vehicle_weapon_pitch')


@entity('unit_lw_airboat', networked=True)
class UnitLWAirboat(UnitLWJeep):
    AnimStateClass = LWAirboatAnimState
    visual_style = 'airboat'
    garrisonable = False
    seat_count = 0

    gun_range = PULSE_RANGE
    gun_damage = PULSE_DAMAGE
    gun_interval = PULSE_INTERVAL
    gun_arc_left = 72.0             # the cannon is mounted on one side
    gun_arc_right = 160.0
    gun_base_attachment = 'gun'

    full_speed = 520.0
    acceleration_rate = 750.0
    braking = 300.0                 # much slower to stop than the jeep: it glides
    turn_rate = 190.0               # the fan and rudder swing it round sharply...
    turn_accel = 650.0
    turn_radius = 130.0
    corner_speed = 0.3              # ...so it swivels first, then thrusts
    reverse_speed = 260.0
    reverse_range = 380.0
    reverse_flips = False
    creep_speed = 0.0               # it can turn on the spot
    grip = 0.0
    fits_turns = True               # slows down for a destination inside its turning circle

    # Thrown when it blows up, one each and in this order (the jeep throws its wheels).
    chunkmodelnames = [
        'models/gibs/airboat_broken_engine.mdl',
        'models/gibs/metal_gib1.mdl',
        'models/gibs/metal_gib2.mdl',
        'models/gibs/metal_gib4.mdl',
    ]
    gibsthrown = 0

    def ThrowFlamingGib(self):
        # The stock version picks a model at random, so offer it one at a time to get each part once.
        parts = type(self).chunkmodelnames
        self.chunkmodelnames = [parts[self.gibsthrown % len(parts)]]
        self.gibsthrown += 1
        super(UnitLWAirboat, self).ThrowFlamingGib()

    def MaxTurnRate(self, radius):
        return self.turn_rate       # steering comes from the fan, so speed makes no difference

    def PostOnNewModel(self):
        # Skips the stock vehicle step that measures the wheels.
        super(UnitBaseVehicle, self).PostOnNewModel()

    def Precache(self):
        super(UnitLWAirboat, self).Precache()
        for sound in SOUNDS:
            self.PrecacheScriptSound(sound)

    def CreateComponents(self):
        super(UnitLWAirboat, self).CreateComponents()
        # Barely any grip or friction of its own, so RollAlong below decides how it slides.
        self.locomotion.acceleration = 1.0
        self.locomotion.worldfriction = 1.0

    travel = None               # the way it is really sliding, separate from where the nose points

    def RollAlong(self, dt):
        """Travel swings round after the nose, so it drifts through turns and glides to a stop."""
        velocity = self.GetAbsVelocity()
        if self.travel is None:
            self.travel = (velocity.x, velocity.y)
        rad = math.radians(self.heading)
        targetx, targety = math.cos(rad) * self.throttle, math.sin(rad) * self.throttle
        near = self.destination_distance < NEAR_DISTANCE and not self.controllerplayer
        blend = 1.0 - math.exp(-(SLIDE_NEAR if near else SLIDE) * dt)
        x = self.travel[0] + (targetx - self.travel[0]) * blend
        y = self.travel[1] + (targety - self.travel[1]) * blend
        self.travel = (x, y)
        if x * x + y * y > 1.0:
            self.SetAbsVelocity(Vector(x, y, velocity.z))

    if isserver:
        def Wanted(self, wanted):
            """Head straight for the destination when nothing is in the way. Sliding confuses the
            pathfinder's own directions, so those are only used to get around obstacles."""
            if not wanted:
                return wanted
            goal = self.navigator.path.goalpos
            if goal is None or goal.IsZero():
                return wanted
            origin = self.GetAbsOrigin()
            dx, dy = goal.x - origin.x, goal.y - origin.y
            flat = math.sqrt(dx * dx + dy * dy)
            if flat < 1.0:
                return wanted
            # Two lines, one along each side of the hull.
            sidex, sidey = -dy / flat * 36.0, dx / flat * 36.0
            for offset in (-1.0, 1.0):
                start = Vector(origin.x + sidex * offset, origin.y + sidey * offset, origin.z + 28.0)
                end = Vector(goal.x + sidex * offset, goal.y + sidey * offset, goal.z + 28.0)
                tr = trace_t()
                UTIL_TraceLine(start, end, MASK_NPCSOLID_BRUSHONLY, self, COLLISION_GROUP_NONE, tr)
                if tr.fraction < 1.0:
                    return wanted
            return math.degrees(math.atan2(dy, dx)), self.mv.maxspeed

        def PerformLocomotion(self):
            super(UnitLWAirboat, self).PerformLocomotion()
            # The pathfinder tries to "correct" any sideways drift and ends up steering in circles,
            # so between moves it is shown a velocity that points along the nose.
            if not self.controllerplayer and self.heading is not None and abs(self.throttle) >= 1.0:
                rad = math.radians(self.heading)
                self.SetAbsVelocity(Vector(math.cos(rad) * self.throttle, math.sin(rad) * self.throttle,
                                           self.GetAbsVelocity().z))

    def SetGunPose(self):
        animstate = self.animstate
        if getattr(animstate, 'jeepgunyaw', None) is None:
            return
        self.SetPoseParameter(animstate.jeepgunyaw, PoseForYaw(self.gunyaw))
        self.SetPoseParameter(animstate.jeepgunpitch, Limit(self.gunpitch, -60.0, 10.0))
        self.InvalidateBoneCache()

    if isserver:
        def ShotEffects(self, endpos, normal):
            muzzle = self.MuzzlePosition()
            UTIL_Tracer(muzzle, endpos, self.entindex(), TRACER_DONT_USE_ATTACHMENT, 6500, False, 'AR2Tracer')
            data = CEffectData()
            data.origin = endpos
            data.normal = normal
            DispatchEffect('AR2Impact', data)
            self.shotside = 1 - getattr(self, 'shotside', 0)
            self.EmitSound(SOUNDS[self.shotside])

        def ControlWeapons(self, buttons):
            if buttons & IN_ATTACK:
                self.StartRangeAttack(None)

    def OnButtonsChanged(self, buttons, buttonschanged):
        pass                        # no turbo yet


class LWAirboatInfo(LWJeepInfo):
    name = 'unit_lw_airboat'
    cls_name = 'unit_lw_airboat'
    displayname = 'Rebel Airboat'
    description = 'Fast, sliding skirmisher with a rapid-fire pulse cannon. Lightly armoured.'
    modelname = 'models/airboat.mdl'
    health = 380
    maxspeed = 520
    population = 3
    abilities = {
        8: 'attackmove',
        9: 'holdposition',
        10: 'patrol',
    }
    attacks = 'AttackGun'

    class AttackGun(LWJeepInfo.AttackGun):
        maxrange = PULSE_RANGE
        attackspeed = PULSE_INTERVAL
        damage = int(PULSE_DAMAGE)
