# The jeep body you actually see (client only). Python 3.4 - no f-strings.
#
# The game always draws units flat, so the real unit model is made invisible and a look-alike copy is drawn in
# its place. The copy leans in turns, sits back at speed and dives under braking on stiff springs; its wheels move on their suspension to stay
# on the ground; the driver rides on it. Purely cosmetic: hitboxes, shooting and movement are unchanged.
import math
import traceback

from srcbase import *
from vmath import Vector, QAngle
from entities import CBaseAnimating, RenderMode_t
from utils import UTIL_TraceLine, trace_t
from particles import *                  # CNewParticleEffect, PrecacheParticleSystem
from srcbuiltins import RegisterPerFrameMethod, IsPerFrameMethodRegistered

# ---- tuning: bigger numbers = more exaggerated ----------------------------------------------------
LEAN_PER_ACCEL = 0.012      # degrees of body roll per unit/s^2 of sideways force in a turn
LEAN_MAX = 12.0
SPEED_SQUAT = 3.0           # degrees the jeep sits back at full normal speed (more while boosting)
SQUAT_PER_ACCEL = 0.012     # extra degrees of nose up per unit/s^2 while pulling away
DIVE_PER_ACCEL = 0.014      # degrees of nose down per unit/s^2 of braking
NOSE_MAX = 9.0              # most it tips back or forward
STIFFNESS = 170.0           # body spring: higher = snappier
DAMPING = 22.0              # lower = wobbles longer (26 would not wobble at all)
SHOT_KICK = 150.0           # degrees/s of rock from a charged shot
RAM_KICK = 130.0            # degrees/s of nose dive from hitting something
FULL_SPEED = 450.0          # the unit's normal top speed

# Half-Life 2's own buggy dust, kept for moments that kick the ground up: pulling away and boosting.
DUST_EFFECT = 'WheelDust'
LAUNCH_ACCEL = 300.0        # dust while speeding up harder than this...
LAUNCH_SPEED = 300.0        # ...and still slower than this
BOOST_SPEED = 550.0         # dust above this speed (only reached by boosting)

DRIVER_MODEL = 'models/humans/group03/male_07.mdl'
DRIVER_SEQUENCES = ('Sit_Chair', 'silo_sit')
NO_AIM = -1000.0            # networked "this seat is not aiming"
# Tried in order; the first the model has is used.
AIM_SEQUENCES = {'smg1': ('crouch_aim_smg1', 'Crouch_idle_smg1', 'shoot_smg1'),
                 'pistol': ('crouch_aim_pistol', 'Crouch_idle_pistol', 'shootp1'),
                 'rifle': ('crouch_aim_smg1', 'crouch_aim_ar2', 'shoot_ar2')}
WHEEL_TRAVEL = 14.6
WHEEL_REST = 0.5


class JeepStyle(object):
    model = 'models/buggy.mdl'
    bodygroup = 1                   # switches the tau cannon on
    # Relative to the body's vehicle_driver_eyes attachment. Negative pitch leans the driver back.
    driver_offset = Vector(22.0, 0.0, -44.0)
    driver_angles = QAngle(-20.0, 0.0, 0.0)
    # Wheel positions in the model (x = right, y = forward).
    wheels = (('fl', -41.0, 43.0), ('fr', 41.0, 43.0), ('rl', -42.0, -92.0), ('rr', 41.0, -92.0))
    rear_lift = 92.0                # ride higher when tipped back so this much tail stays above ground
    # Poses copied from the real (hidden) unit, which the game and the cannon code keep up to date.
    poses = ('vehicle_weapon_yaw', 'vehicle_weapon_pitch', 'vehicle_steer', 'vehicle_wheel_fl_spin',
             'vehicle_wheel_fr_spin', 'vehicle_wheel_rl_spin', 'vehicle_wheel_rr_spin', 'gun_spin')
    lean = LEAN_PER_ACCEL
    lean_max = LEAN_MAX
    squat = SPEED_SQUAT
    squat_accel = SQUAT_PER_ACCEL
    dive_accel = DIVE_PER_ACCEL
    dust = True
    floats = False
    fan = False
    seats = (Vector(17.0, -38.0, 20.0),)   # passengers, in the model (x = right, y = forward): the empty side


class JalopyStyle(JeepStyle):
    model = 'models/vehicle.mdl'
    bodygroup = None                # no cannon
    driver_offset = Vector(22.0, 0.0, -30.0)
    poses = ('vehicle_steer', 'vehicle_wheel_fl_spin', 'vehicle_wheel_fr_spin', 'vehicle_wheel_rl_spin',
             'vehicle_wheel_rr_spin')
    wheels = (('fl', -39.0, 41.0), ('fr', 40.0, 42.0), ('rl', -31.0, -87.0), ('rr', 33.0, -88.0))
    rear_lift = 100.0
    # Where passengers sit, in the model (x = right, y = forward, z = up): beside the driver, then two in the
    # back of the cab. The model's own seat points are not usable.
    seats = (Vector(18.0, -9.0, 18.0), Vector(-17.0, -50.0, 16.0), Vector(17.0, -50.0, 16.0))


class AirboatStyle(JeepStyle):
    model = 'models/airboat.mdl'
    bodygroup = 'Weapon'
    driver_offset = Vector(16.0, 0.0, -46.0)    # hips on the seat, hands at the stick
    driver_angles = QAngle(-6.0, 0.0, 0.0)
    wheels = ()
    rear_lift = 0.0
    poses = ('vehicle_weapon_yaw', 'vehicle_weapon_pitch')
    lean = -0.006                   # negative: banks into turns like a boat
    lean_max = 7.0
    squat = 2.0
    squat_accel = 0.008
    dive_accel = 0.008
    dust = False
    floats = True                   # drawn on the water surface, not the river bed
    fan = True
    seats = ()


STYLES = {'jeep': JeepStyle, 'airboat': AirboatStyle, 'jalopy': JalopyStyle}


def Limit(value, low, high):
    return max(low, min(high, value))


class Spring(object):
    def __init__(self, stiffness, damping):
        self.stiffness, self.damping = stiffness, damping
        self.value = 0.0
        self.speed = 0.0

    def Step(self, target, dt):
        self.speed += ((target - self.value) * self.stiffness - self.speed * self.damping) * dt
        self.value += self.speed * dt
        return self.value


class JeepVisual(object):
    def __init__(self, unit):
        self.unit = unit.GetHandle()
        self.style = STYLES[unit.visual_style]
        self.fanangle = 0.0
        self.body = None
        self.driver = None
        self.riders = {}            # seat -> (what it shows, figure, gun)
        self.lean = Spring(STIFFNESS, DAMPING)      # positive = right side down
        self.nose = Spring(STIFFNESS, DAMPING)      # positive = nose up
        self.heave = Spring(300.0, 30.0)            # units up/down, only moved by hits
        self.height = None
        self.emitters = {}          # wheel -> running particle effect
        self.speed = 0.0
        self.accel = 0.0
        self.yawrate = 0.0
        self.shots = unit.shotcount
        self.rams = unit.ramcount

    def Create(self):
        body = CBaseAnimating()
        style = self.style
        if not body.InitializeAsClientEntity(style.model, False):
            return False
        group = style.bodygroup
        if group is not None:
            if not isinstance(group, int):
                group = body.FindBodygroupByName(group)
            body.SetBodygroup(group, 1)             # the cannon
        PrecacheParticleSystem(DUST_EFFECT)
        self.body = body
        self.header = body.GetModelPtr()
        self.poses = [body.LookupPoseParameter(self.header, name) for name in style.poses]
        self.wheels = [(body.LookupPoseParameter(self.header, 'vehicle_wheel_%s_height' % name), x, y)
                       for name, x, y in style.wheels]
        self.fanpose = body.LookupPoseParameter(self.header, 'Prop_Spin') if style.fan else -1
        self.rudder = body.LookupPoseParameter(self.header, 'vehicle_steer') if style.fan else -1
        if style.fan:
            # The model has no propeller unless the blades are switched on. Its Prop_Blur2 disc is left off:
            # the game does not ship that material, so it draws as a pink and black checkerboard.
            body.SetBodygroup(body.FindBodygroupByName('Prop_Solid'), 1)

        driver = CBaseAnimating()
        if driver.InitializeAsClientEntity(DRIVER_MODEL, False):
            for name in DRIVER_SEQUENCES:
                sequence = driver.LookupSequence(name)
                if sequence >= 0:
                    driver.ResetSequence(sequence)
                    break
            driver.SetParent(body, body.LookupAttachment('vehicle_driver_eyes'))
            driver.SetLocalOrigin(style.driver_offset)
            driver.SetLocalAngles(style.driver_angles)
            self.driver = driver
        return True

    def MakeRider(self, seat, info):
        model, gunmodel = (info.split('|') + [''])[:2]
        rider = CBaseAnimating()
        if not rider.InitializeAsClientEntity(model, False):
            return None
        rider.SetParent(self.body)
        rider.SetLocalOrigin(self.style.seats[seat])
        gun = None
        if gunmodel:
            gun = CBaseAnimating()
            if gun.InitializeAsClientEntity(gunmodel, False):
                gun.SetParent(rider)
                gun.AddEffects(EF_BONEMERGE)        # held in the figure's hands
            else:
                gun = None
        return [info, rider, gun, None]

    def RemoveRider(self, seat):
        entry = self.riders.pop(seat, None)
        if entry:
            for entity in (entry[2], entry[1]):
                if entity:
                    entity.Remove()

    def UpdateRiders(self, unit):
        for seat in range(len(self.style.seats)):
            info = getattr(unit, 'seat%d' % seat, '')
            entry = self.riders.get(seat)
            if entry and entry[0] != info:
                self.RemoveRider(seat)
                entry = None
            if not info:
                continue
            if not entry:
                entry = self.MakeRider(seat, info)
                if not entry:
                    continue
                self.riders[seat] = entry
            rider = entry[1]
            aim = getattr(unit, 'aim%d' % seat, NO_AIM)
            aiming = aim != NO_AIM
            if aiming != entry[3]:
                entry[3] = aiming
                names = DRIVER_SEQUENCES
                if aiming:
                    gun = info.split('|')[-1]
                    kind = 'pistol' if 'pistol' in gun else 'smg1' if 'smg' in gun else 'rifle'
                    names = AIM_SEQUENCES[kind]
                for name in names:
                    sequence = rider.LookupSequence(name)
                    if sequence >= 0:
                        rider.ResetSequence(sequence)
                        break
            # The model faces its own +y, so 90 is straight ahead.
            yaw = aim - unit.GetAbsAngles().y + 90.0 if aiming else 90.0
            rider.SetLocalAngles(QAngle(0.0, yaw, 0.0))

    def Emit(self, key, wanted, position):
        """Keep one emitter running at position while wanted. These effects never end by themselves."""
        effect = self.emitters.get(key)
        if wanted:
            if effect is None:
                effect = CNewParticleEffect.Create(None, DUST_EFFECT)
                if not effect:
                    return
                self.emitters[key] = effect
            effect.SetControlPoint(0, position)
        elif effect is not None:
            # Puffs already in the air are left to fade out.
            effect.StopEmission(False, False, False, False)
            del self.emitters[key]

    def StopDust(self, clear=False):
        for effect in self.emitters.values():
            effect.StopEmission(False, clear, False, False)
        self.emitters.clear()

    def Dust(self, unit, ground):
        speed = abs(self.speed)
        kick = (self.accel > LAUNCH_ACCEL and 30.0 < self.speed < LAUNCH_SPEED) or speed > BOOST_SPEED
        origin = unit.GetAbsOrigin()
        rad = math.radians(unit.GetAbsAngles().y)
        forwardx, forwardy = math.cos(rad), math.sin(rad)
        for wheel, x, y in self.style.wheels[2:]:    # the rear wheels
            position = Vector(origin.x + forwardx * y + forwardy * x, origin.y + forwardy * y - forwardx * x,
                              ground + 4.0)
            self.Emit(wheel, kick, position)

    def Destroy(self):
        self.StopDust()
        for seat in list(self.riders):
            self.RemoveRider(seat)
        for entity in (self.driver, self.body):
            if entity:
                entity.Remove()
        self.driver = None
        self.body = None

    def SetShown(self, shown):
        entities = [self.body, self.driver]
        for entry in self.riders.values():
            entities += entry[1:3]
        for entity in entities:
            if not entity:
                continue
            if shown:
                entity.RemoveEffects(EF_NODRAW)
            else:
                entity.AddEffects(EF_NODRAW)

    def Motion(self, unit, dt):
        """Ease towards the speed and turn rate the server reports, and see how fast the speed changes."""
        previous = self.speed
        self.speed += (unit.drivespeed - self.speed) * (1.0 - math.exp(-dt / 0.12))
        self.accel += ((self.speed - previous) / dt - self.accel) * (1.0 - math.exp(-dt / 0.1))
        self.yawrate += (unit.driveturn - self.yawrate) * (1.0 - math.exp(-dt / 0.12))

    def Height(self, unit, dt):
        """Where to draw the body. The unit itself hops a little as it moves, so follow the ground instead."""
        origin = unit.GetAbsOrigin()
        tr = trace_t()
        mask, above, reach = MASK_NPCSOLID_BRUSHONLY, 32.0, 30.0
        if self.style.floats:
            mask, above, reach = mask | MASK_WATER, 80.0, 80.0
        UTIL_TraceLine(Vector(origin.x, origin.y, origin.z + above), Vector(origin.x, origin.y, origin.z - 64.0),
                       mask, unit, COLLISION_GROUP_NONE, tr)
        # Without ground close by (on a prop, or really in the air) stick with the unit.
        ground = tr.endpos.z if tr.fraction < 1.0 and abs(tr.endpos.z - origin.z) < reach else origin.z
        if self.height is None or abs(ground - self.height) > 40.0:
            self.height = ground
        self.height += (ground - self.height) * (1.0 - math.exp(-dt / 0.08))
        return self.height

    def Kicks(self, unit, gunyaw):
        if unit.shotcount != self.shots:
            self.shots = unit.shotcount
            rad = math.radians(gunyaw)
            self.nose.speed += math.cos(rad) * SHOT_KICK * 0.7      # shot forwards: nose jumps
            self.lean.speed += math.sin(rad) * SHOT_KICK            # shot to the left: rock to the right
            self.heave.speed += 40.0
        if unit.ramcount != self.rams:
            self.rams = unit.ramcount
            self.nose.speed -= RAM_KICK
            self.heave.speed += 70.0

    def Update(self, dt):
        unit = self.unit
        body = self.body
        # Hide the real model. Done every frame in case the game resets it.
        # Fully transparent, not switched off, so the game still draws the team colour outline.
        unit.SetRenderMode(RenderMode_t.kRenderTransAlpha)
        unit.SetRenderAlpha(0)
        unit.AddEffects(EF_NOSHADOW)

        shown = not unit.IsDormant() and unit.FOWShouldShow()
        self.UpdateRiders(unit)
        self.SetShown(shown)
        if not shown:
            self.height = None
            self.StopDust(clear=True)       # nothing may give away a jeep hidden in the fog
            return

        self.Motion(unit, dt)
        self.Kicks(unit, unit.gunyaw)

        # Weight goes to the outside of a turn, back with speed and throttle, forward under braking.
        sideways = self.speed * math.radians(self.yawrate)
        style = self.style
        leantarget = Limit(sideways * style.lean, -style.lean_max, style.lean_max)
        # Ignore small changes in speed so a steady run stays steady.
        accel = math.copysign(max(0.0, abs(self.accel) - 120.0), self.accel)
        squat = style.squat * Limit(self.speed / FULL_SPEED, 0.0, 1.5)
        nosetarget = Limit(squat + accel * (style.squat_accel if accel > 0 else style.dive_accel), -NOSE_MAX, NOSE_MAX)
        # Small steps keep the springs stable when the frame rate is low.
        steps = 1 + int(dt / 0.012)
        for i in range(steps):
            lean = self.lean.Step(leantarget, dt / steps)
            nose = self.nose.Step(nosetarget, dt / steps)
            heave = self.heave.Step(0.0, dt / steps)
        lean = Limit(lean, -18.0, 18.0)
        nose = Limit(nose, -11.0, 11.0)
        heave = Limit(heave, -4.0, 6.0)
        # Tipping far back would push the long rear end into the ground, so ride a little higher.
        if style.rear_lift:
            heave += max(0.0, style.rear_lift * math.sin(math.radians(nose)) - 7.0)

        origin = unit.GetAbsOrigin()
        ground = self.Height(unit, dt)
        body.SetAbsOrigin(Vector(origin.x, origin.y, ground + heave))
        if style.dust:
            self.Dust(unit, ground)
        # The model faces its own +y axis, so its "pitch" rolls the jeep and its "roll" pitches it.
        body.SetAbsAngles(QAngle(lean, unit.GetAbsAngles().y - 90.0, nose))

        for index in self.poses:
            if index >= 0:
                body.SetPoseParameter(self.header, index, unit.GetPoseParameter(index))
        if self.fanpose >= 0:
            # The fan idles and spins up with speed; the rudder follows the turn.
            self.fanangle = (self.fanangle + (500.0 + abs(self.speed) * 3.0) * dt) % 360.0
            body.SetPoseParameter(self.header, self.fanpose, self.fanangle - 180.0)
            body.SetPoseParameter(self.header, self.rudder, Limit(-self.yawrate / 110.0, -1.0, 1.0))
        # Move each wheel against the body's tilt so it stays on the ground.
        leanrad, noserad = math.radians(lean), math.radians(nose)
        for index, x, y in self.wheels:
            if index >= 0:
                lifted = heave - x * math.sin(leanrad) + y * math.sin(noserad)
                body.SetPoseParameter(self.header, index, Limit(WHEEL_REST + lifted / WHEEL_TRAVEL, 0.0, 1.0))
        body.InvalidateBoneCache()


# ---- bookkeeping ----------------------------------------------------------------------------------
visuals = []


def UpdateVisuals():
    # An exception would unregister this for good and leave every jeep invisible, so never let one out.
    for visual in list(visuals):
        try:
            if not visual.unit:
                visual.Destroy()
                visuals.remove(visual)
            elif visual.body:
                visual.Update(Limit(gpGlobals.frametime, 0.001, 0.1))
        except Exception:
            traceback.print_exc()
            visuals.remove(visual)
            visual.Destroy()
            if visual.unit:
                visual.unit.SetRenderMode(RenderMode_t.kRenderNormal)    # fall back to the plain model
                visual.unit.SetRenderAlpha(255)


def AddVisual(unit):
    visual = JeepVisual(unit)
    if not visual.Create():
        return None
    visuals.append(visual)
    # Checked every time: a map change clears registered methods.
    if not IsPerFrameMethodRegistered(UpdateVisuals):
        RegisterPerFrameMethod(UpdateVisuals)
    return visual


def RemoveVisual(visual):
    if visual in visuals:
        visuals.remove(visual)
    visual.Destroy()
