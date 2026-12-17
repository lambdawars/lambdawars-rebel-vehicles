# Rebel Jeep: the stock unit_jeep with a driver, car-like handling with a leaning body (visual.py), a turning tau gun, a charged tau shot
# and a ram boost. Python 3.4 - no f-strings.
#
# RTS play:       right click to move/attack as usual. Abilities: "Tau Charged Shot" (click a target) and
#                 "Ram Boost" (click where to charge).
# Direct control: W/S = drive, A/D = steer, mouse = aim the cannon, left mouse = fire, hold right mouse =
#                 charge, release = fire, shift = ram boost.
import math
import random

from srcbase import *
from vmath import Vector, QAngle, AngleVectors, vec3_origin
from entities import entity
from fields import VectorField, IntegerField, FloatField, StringField
from unit_helper import UnitVehicleAnimState
from core.abilities import AbilityTarget, AbilityBase
from playermgr import ListAlliesOfOwnerNumber
from wars_game.units.jeep import UnitJeep, UnitJeepAnimState, JeepInfo

from lwjeep.visual import DRIVER_MODEL, STYLES, NO_AIM

if isclient:
    from lwjeep.visual import AddVisual, RemoveVisual

if isserver:
    from entities import CTakeDamageInfo, D_HT
    from entities import CBeam, CSprite, RenderMode_t, RenderFx_t
    from utils import UTIL_Remove, UTIL_TraceLine, trace_t, UTIL_EntitiesInSphere
    from gameinterface import CPVSFilter, CPASAttenuationFilter, CRecipientFilter
    from sound import CSoundEnvelopeController, CHAN_STATIC, ATTN_NORM
    from te import te
    from core.units import BehaviorGeneric, UnitBaseCombat
    from utils import UTIL_FindPosition, FindPositionInfo, UTIL_DropToFloor
    from wars_game.abilities.heal import NeedsHealing

# ---- tuning -------------------------------------------------------------------------------------
GUN_RANGE = 900.0
GUN_DAMAGE = 14.0
GUN_INTERVAL = 0.3

CHARGE_RANGE = 1100.0
CHARGE_TIME = 1.5           # seconds to full charge (RTS ability always charges fully)
CHARGE_DAMAGE_MIN = 40.0
CHARGE_DAMAGE_MAX = 280.0
CHARGE_SPLASH_RADIUS = 128.0

BOOST_DURATION = 2.0
BOOST_COOLDOWN = 8.0
BOOST_EXTRA_SPEED = 350.0
RAM_RADIUS = 110.0
RAM_DAMAGE = 90.0

# Handling. Speeds are units per second, turn rates degrees per second.
FULL_SPEED = 450.0          # normal top speed
ACCELERATION = 1000.0       # pulling away: about 0.6s to full speed, easing in and out
BRAKING = 520.0             # slowing for the destination
HARD_STOP = 800.0          # stopping when told to stop
TURN_RATE = 140.0           # fastest the body turns
TURN_ACCEL = 420.0          # how quickly the turn builds up, so it eases in and out
TURN_RADIUS = 100.0         # it has to be rolling to turn: tighter circles need less speed
CORNER_SPEED = 0.6          # fraction of speed kept in the sharpest turns
REVERSE_SPEED = 220.0
REVERSE_RANGE = 260.0       # backs up to a spot behind it that is closer than this
GRIP = 0.9                  # share of sideways sliding removed each step (1 = on rails)

# Cannon. The model allows 120 degrees to each side.
GUN_ARC = 110.0
GUN_TURN_RATE = 200.0
GUN_ALIGNED = 8.0           # may fire when this close to the target
MUZZLE_GLOW = 'sprites/blueflare1.vmt'
CRACKLE_BEAM = 'sprites/lgtning.vmt'


# Carrying: select rebels and right click a car. "Unload" lets them out.
CRASH_DAMAGE = 30.0         # taken by each rebel on board when the car is destroyed
CARE_INTERVAL = 1.0         # how often medics and engineers on board do their work
MEDIC_HEAL = 8              # health per second each medic gives one wounded ally
MEDIC_ENERGY = 4.0          # energy that costs the medic per second
MEDIC_REACH = 192.0         # allies on foot this close to the car can be healed too
ENGINEER_REPAIR = 10        # vehicle health per second per engineer


def AngleDelta(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


def Limit(value, low, high):
    return max(low, min(high, value))


class LWJeepAnimState(UnitJeepAnimState):
    def Update(self, eyeYaw, eyePitch):
        # Skip the stock jeep's aiming (it only tracks enemies) and drive the cannon from gunaimpoint.
        UnitVehicleAnimState.Update(self, eyeYaw, eyePitch)
        self.outer.UpdateGunPose()


# ---- behaviour for the charged shot -------------------------------------------------------------
if isserver:
    class ActionDoJeepTauShot(BehaviorGeneric.ActionAbility):
        def OnStart(self):
            return self.SuspendFor(ActionJeepTauShot, 'Charging tau cannon', self.order, self)

        def OnResume(self):
            self.changetoidleonlostorder = True
            if self.outer.curorder == self.order:
                self.order.Remove(dispatchevent=False)
            return super(ActionDoJeepTauShot, self).OnResume()

        def OnEnd(self):
            super(ActionDoJeepTauShot, self).OnEnd()
            if not self.order.ability.stopped:
                self.order.ability.Cancel()

    class ActionJeepTauShot(BehaviorGeneric.ActionMoveInRangeAndFace):
        def Init(self, order, parent_action):
            target = order.target if order.target else order.position
            # Facing cone -1: the cannon turns to the target, the body does not have to.
            super(ActionJeepTauShot, self).Init(target, CHARGE_RANGE, -1.0)
            self.parent_action = parent_action
            self.ability = order.ability

        def OnInRangeAndFacing(self):
            outer = self.outer
            ability = self.ability
            ability.SetNotInterruptible()
            target = self.target
            if hasattr(target, 'WorldSpaceCenter'):
                outer.StartTauCharge(target=target)
            else:
                outer.StartTauCharge(position=Vector(target.x, target.y, target.z + 32.0))
            ability.SetRecharge(outer)
            ability.Completed()
            return self.Done('Charging')


# ---- abilities ----------------------------------------------------------------------------------
class AbilityJeepTauShot(AbilityTarget):
    name = 'lwjeep_taushot'
    displayname = 'Tau Charged Shot'
    description = 'Charge the tau cannon, then fire a heavy blast that damages everything around the hit.'
    image_name = 'vgui/rebels/abilities/ability_tau_alt_fire'
    rechargetime = 15

    if isserver:
        def DoAbility(self):
            data = self.mousedata
            if not self.TakeResources(refundoncancel=True):
                self.Cancel(cancelmsg='#Ability_NotEnoughResources')
                return
            target = data.ent if data.ent and not data.ent.IsWorld() else None
            if target and target.IRelationType(self.unit) != D_HT:
                target = None
            self.unit.AbilityOrder(ability=self, target=target, position=data.endpos)

        behaviorgeneric_action = ActionDoJeepTauShot


class AbilityJeepRam(AbilityTarget):
    name = 'lwjeep_ram'
    displayname = 'Ram Boost'
    description = 'Hit the turbo and plow through enemies on the way to the target point.'
    image_name = 'vgui/abilities/charge.vmt'
    rechargetime = BOOST_COOLDOWN

    if isserver:
        def DoAbility(self):
            data = self.mousedata
            if not self.TakeResources(refundoncancel=True):
                self.Cancel(cancelmsg='#Ability_NotEnoughResources')
                return
            unit = self.unit
            unit.MoveOrder(data.groundendpos)
            unit.StartBoost()
            self.SetRecharge(unit)
            self.Completed()


class AbilityLWVehicleUnload(AbilityBase):
    name = 'lwvehicle_unload'
    displayname = 'Unload'
    description = 'Let everyone on board out next to the car.'
    image_name = 'vgui/abilities/exit_building.vmt'
    serveronly = True

    def Init(self):
        super(AbilityLWVehicleUnload, self).Init()
        self.SelectGroupUnits()
        for unit in self.units:
            unit.UnGarrisonAll()
        self.Completed()


# ---- unit ---------------------------------------------------------------------------------------
@entity('unit_lw_jeep', networked=True)
class UnitLWJeep(UnitJeep):
    AnimStateClass = LWJeepAnimState
    visual_style = 'jeep'               # which look visual.py gives it
    # What differs between vehicles; see the tuning block above for what each means.
    gun_range = GUN_RANGE
    gun_damage = GUN_DAMAGE
    gun_interval = GUN_INTERVAL
    gun_arc_left = GUN_ARC
    gun_arc_right = GUN_ARC
    gun_base_attachment = 'gun_ref'
    full_speed = FULL_SPEED
    acceleration_rate = ACCELERATION
    braking = BRAKING
    turn_rate = TURN_RATE
    turn_accel = TURN_ACCEL
    turn_radius = TURN_RADIUS
    corner_speed = CORNER_SPEED
    reverse_speed = REVERSE_SPEED
    reverse_range = REVERSE_RANGE
    grip = GRIP
    fits_turns = False
    creep_speed = 90.0                  # how fast it moves while turning round to bring the gun to bear
    reverse_flips = True                # steering swaps over when backing up, as with a car
    destination_distance = 100000.0
    # Infantry navigator for quick path following; SteerVehicle below makes it move like a car.
    if isserver:
        NavigatorClass = UnitBaseCombat.NavigatorClass

    driver = None
    boostendtime = 0.0
    nextboosttime = 0.0
    boostmodifier = None
    boosthits = None
    chargefiretime = None
    chargetarget = None
    chargeposition = None
    manualcharge = False
    chargeglow = None
    visual = None           # client only: the leaning body, see visual.py

    garrisonable = True     # lets the rebels' boarding order target it
    seat_count = 1
    riders = None           # server: one slot per seat
    nextcaretime = 0.0
    passengers = IntegerField(value=0, networked=True)
    # What clients draw in each seat: "model|weapon model", and the world yaw being aimed at.
    seat0 = StringField(value='', networked=True)
    seat1 = StringField(value='', networked=True)
    seat2 = StringField(value='', networked=True)
    seat3 = StringField(value='', networked=True)
    aim0 = FloatField(value=NO_AIM, networked=True)
    aim1 = FloatField(value=NO_AIM, networked=True)
    aim2 = FloatField(value=NO_AIM, networked=True)
    aim3 = FloatField(value=NO_AIM, networked=True)

    # Counted up so clients can rock the body when these happen.
    shotcount = IntegerField(value=0, networked=True)
    ramcount = IntegerField(value=0, networked=True)
    # How it is really driving, for the body's lean. Clients only get positions in uneven bursts.
    drivespeed = FloatField(value=0.0, networked=True)     # forwards, negative in reverse
    driveturn = FloatField(value=0.0, networked=True)      # degrees per second, positive = left

    gunaimpoint = VectorField(value=vec3_origin, networked=True)
    gunyaw = 0.0            # relative to the body, positive = left
    gunpitch = 0.0
    gunposetime = 0.0

    lookyaw = 0.0           # where the controlling player is aiming
    heading = None
    turnspeed_now = 0.0
    throttle = 0.0          # current driving speed, ramped up and down
    reversing = False
    steertime = 0.0
    steerwritten = None
    steerwanted = None

    def Precache(self):
        super(UnitLWJeep, self).Precache()
        self.PrecacheModel(DRIVER_MODEL)
        self.PrecacheModel(STYLES[self.visual_style].model)
        self.PrecacheModel(MUZZLE_GLOW)
        self.PrecacheModel(CRACKLE_BEAM)

    def CreateComponents(self):
        super(UnitLWJeep, self).CreateComponents()
        # Stock jeep: acceleration 2.5, stopspeed 50, friction 2.2 (slow to start and slides when stopping).
        self.locomotion.acceleration = 8.0
        self.locomotion.stopspeed = 40
        self.locomotion.worldfriction = 4.5

    # ---- handling ----------------------------------------------------------------------------------
    def TurnHeading(self, wantedrate, dt):
        step = self.turn_accel * dt
        self.turnspeed_now += Limit(wantedrate - self.turnspeed_now, -step, step)
        self.heading = (self.heading + self.turnspeed_now * dt) % 360.0

    def Ramp(self, target, dt):
        """Move the driving speed towards target, never instantly."""
        speed = self.throttle
        if abs(target) > abs(speed) and target * speed >= 0:
            done = min(1.0, abs(speed) / self.full_speed)
            rate = self.acceleration_rate * min(1.0, 0.35 + abs(speed) / 180.0) * (1.0 - 0.4 * done)
            if abs(target) > self.full_speed:
                rate *= 1.8             # boosting
        else:
            rate = self.braking * 1.4 if target else max(HARD_STOP * self.braking / BRAKING, self.braking)
        self.throttle = speed + Limit(target - speed, -rate * dt, rate * dt)

    def RollAlong(self, dt):
        """Drive exactly along the nose at the ramped speed, with no sliding."""
        if abs(self.throttle) < 1.0:
            self.DampSlip()
            return
        rad = math.radians(self.heading)
        self.SetAbsVelocity(Vector(math.cos(rad) * self.throttle, math.sin(rad) * self.throttle,
                                   self.GetAbsVelocity().z))

    def MaxTurnRate(self, radius):
        return min(self.turn_rate, max(25.0, math.degrees(abs(self.throttle) / radius)))

    def DampSlip(self):
        velocity = self.GetAbsVelocity()
        rad = math.radians(self.heading)
        sidex, sidey = math.sin(rad), -math.cos(rad)
        slip = (velocity.x * sidex + velocity.y * sidey) * self.grip
        self.SetAbsVelocity(Vector(velocity.x - sidex * slip, velocity.y - sidey * slip, velocity.z))

    # ---- cannon ------------------------------------------------------------------------------------
    def GunBase(self):
        index = self.LookupAttachment(self.gun_base_attachment)
        if index <= 0:
            return self.GetAbsOrigin() + Vector(0, 0, 48)
        origin, angles = Vector(), QAngle()
        self.GetAttachment(index, origin, angles)
        return origin

    def WantedGunAngles(self):
        """Yaw (relative to the body) and pitch the cannon should have. None when there is no target."""
        point = self.gunaimpoint
        if point.IsZero():
            return None
        delta = point - self.GunBase()
        flat = delta.Length2D()
        if flat < 1.0:
            return None
        yaw = AngleDelta(math.degrees(math.atan2(delta.y, delta.x)), self.GetAbsAngles().y)
        return yaw, -math.degrees(math.atan2(delta.z, flat))

    def UpdateGunPose(self):
        now = gpGlobals.curtime
        dt = Limit(now - self.gunposetime, 0.0, 0.2)
        self.gunposetime = now
        wanted = self.WantedGunAngles()
        yaw, pitch = wanted if wanted else (0.0, 0.0)
        step = GUN_TURN_RATE * dt
        self.gunyaw += Limit(Limit(yaw, -self.gun_arc_right, self.gun_arc_left) - self.gunyaw, -step, step)
        self.gunpitch += Limit(Limit(pitch, -20.0, 20.0) - self.gunpitch, -step, step)
        self.SetGunPose()

    def SetGunPose(self):
        animstate = self.animstate
        if getattr(animstate, 'jeepgunyaw', None) is None:
            return
        self.SetPoseParameter(animstate.jeepgunyaw, -self.gunyaw)
        self.SetPoseParameter(animstate.jeepgunpitch, -self.gunpitch)
        self.InvalidateBoneCache()

    # ---- direct control ------------------------------------------------------------------------------
    def UserCmd(self, cmd):
        # Replaces the stock handler, which strafes like infantry: here A/D steer and the mouse only aims.
        dt = gpGlobals.frametime
        if self.heading is None:
            self.heading = self.GetAbsAngles().y
        target = 0.0
        if cmd.forwardmove > 0:
            target = self.mv.maxspeed
        elif cmd.forwardmove < 0:
            target = -self.reverse_speed
        self.Ramp(target, dt)
        rate = 0.0
        if cmd.sidemove:
            rate = self.MaxTurnRate(self.turn_radius * 0.7)
            if cmd.sidemove > 0:
                rate = -rate
            if self.throttle < 0 and self.reverse_flips:
                rate = -rate
        self.TurnHeading(rate, dt)

        mv = self.mv
        mv.forwardmove = self.throttle
        mv.sidemove = 0
        mv.upmove = 0
        mv.jump = False
        mv.idealviewangles = QAngle(0, self.heading, 0)
        self.eyeyaw = cmd.viewangles.y
        self.lookyaw = cmd.viewangles.y
        mv.interval = dt
        self.RollAlong(dt)
        self.locomotion.PerformMovement(mv)
        self.DampSlip()

        if isserver:
            self.UpdateGunAim()
            self.ControlWeapons(cmd.buttons)

    if isserver:
        def PerformLocomotion(self):
            now = gpGlobals.curtime
            dt = Limit(now - self.steertime, 0.001, 0.1)
            self.steertime = now
            self.SteerVehicle(dt)
            super(UnitLWJeep, self).PerformLocomotion()
            if not self.controllerplayer:
                self.DampSlip()
            self.ReportMotion()
            self.CarryRiders()

        def PerformLocomotionFacingOnly(self):
            # The stock version spins the unit on the spot. A jeep brakes to a stop instead.
            if self.controllerplayer:
                super(UnitLWJeep, self).PerformLocomotionFacingOnly()
                return
            self.mv.forwardmove = 0
            self.mv.sidemove = 0
            self.steerwritten = None
            self.PerformLocomotion()

        def MoveOrder(self, position, angle=None, selection=None, target=None, repeat=False):
            # No "turn to face this way" on arrival, which would rotate the jeep where it stands.
            return super(UnitLWJeep, self).MoveOrder(position, None, selection, target, repeat)

        def GoalDistance(self):
            try:
                distance = self.navigator.GetGoalDistance()
            except Exception:
                distance = 0.0
            if distance <= 0.0:
                distance = 100000.0
            # The navigator's figure lags, which made it brake late. The order's own spot is always current.
            order = self.curorder
            if order is not None and not order.target and order.position is not None:
                distance = min(distance, (order.position - self.GetAbsOrigin()).Length2D())
            return distance

        def ReportMotion(self):
            velocity = self.GetAbsVelocity()
            rad = math.radians(self.GetAbsAngles().y)
            speed = velocity.x * math.cos(rad) + velocity.y * math.sin(rad)
            # Rounded so they are only sent when something changes.
            self.drivespeed = round(speed / 10.0) * 10.0
            self.driveturn = round(self.turnspeed_now / 5.0) * 5.0 if abs(speed) > 30.0 else 0.0

        def Wanted(self, wanted):
            """(direction, speed) to drive, or None to stop. The jeep does what the pathfinder says."""
            return wanted

        def SteerVehicle(self, dt):
            """Turn the navigator's "go that way" into driving: ramped speed, eased turns, backing up."""
            mv = self.mv
            if self.controllerplayer:
                return              # the player is steering, see UserCmd
            if self.heading is None:
                self.heading = self.GetAbsAngles().y
            # The navigator gives forward/side speeds relative to the view angles; idealviewangles is only
            # where it would like to look.
            forward, side, yaw = mv.forwardmove, mv.sidemove, mv.viewangles.y
            written = self.steerwritten
            if written and abs(forward - written[0]) < 0.5 and abs(side) < 0.5 \
                    and abs(AngleDelta(mv.idealviewangles.y, written[1])) < 0.5:
                # The navigator has not updated since our last step: keep steering to the same place.
                wanted = self.steerwanted
            else:
                speed = math.sqrt(forward * forward + side * side)
                wanted = (yaw - math.degrees(math.atan2(side, forward)), speed) if speed > 1.0 else None
            self.steerwanted = wanted
            wanted = self.Wanted(wanted)

            target = 0.0
            diff = 0.0
            radius = self.turn_radius
            if wanted:
                diff = AngleDelta(wanted[0], self.heading)
                distance = self.GoalDistance()
                self.destination_distance = distance
                if self.reversing:
                    self.reversing = abs(diff) > 100.0 and distance < self.reverse_range * 1.3
                else:
                    self.reversing = abs(diff) > 125.0 and distance < self.reverse_range and self.boostmodifier is None
                if self.reversing:
                    diff = AngleDelta(wanted[0] + 180.0, self.heading)
                    target = -min(wanted[1], self.reverse_speed)
                else:
                    corner = Limit((abs(diff) - 30.0) / 100.0, 0.0, 1.0)
                    target = wanted[1] * (1.0 - (1.0 - self.corner_speed) * corner)
                if self.fits_turns and not self.reversing and abs(diff) > 20.0:
                    # Fastest speed whose turning circle still passes through the destination.
                    fit = math.radians(self.turn_rate) * distance / (2.0 * math.sin(math.radians(min(abs(diff), 90.0))))
                    target = min(target, max(110.0, fit))
                # Ease off coming into the destination.
                if self.boostmodifier is None:      # a ram goes through at full speed
                    limit = math.sqrt(2.0 * self.braking * max(0.0, distance - 55.0)) + 60.0
                    target = Limit(target, -limit, limit)
                if distance < 220.0:
                    radius = self.turn_radius * 0.45     # or it could circle a spot it cannot turn into
            else:
                self.reversing = False
                # Parked: only move if the cannon cannot reach the target, by creeping round.
                gun = self.WantedGunAngles()
                if gun and not -self.gun_arc_right + 5.0 <= gun[0] <= self.gun_arc_left - 5.0:
                    arc = self.gun_arc_left if gun[0] > 0 else self.gun_arc_right
                    diff = gun[0] - math.copysign(arc - 25.0, gun[0])
                    target = self.creep_speed
                    radius = 50.0
            self.Ramp(target, dt)
            turn = self.MaxTurnRate(radius)
            self.TurnHeading(Limit(diff * 3.0, -turn, turn), dt)
            throttle = self.throttle

            mv.forwardmove = throttle
            mv.sidemove = 0
            mv.viewangles = QAngle(0, self.heading, 0)
            mv.idealviewangles = QAngle(0, self.heading, 0)
            self.steerwritten = (throttle, self.heading)
            self.RollAlong(dt)

        def UpdateOnRemove(self):
            self.StopChargeSound()
            self.UnGarrisonAll()
            super(UnitLWJeep, self).UpdateOnRemove()

        def Event_Killed(self, info):
            self.StopChargeSound()
            self.chargefiretime = None
            riders = self.Riders()
            self.UnGarrisonAll()
            attacker = info.GetAttacker()
            for rider in riders:
                rider.TakeDamage(CTakeDamageInfo(attacker, attacker, CRASH_DAMAGE, DMG_CRUSH))
            super(UnitLWJeep, self).Event_Killed(info)

        def UnitThink(self):
            # Deliberately skips UnitJeep.UnitThink: it scales turn speed with velocity (cannot turn when
            # stopped) and spams the near-harmless stock gun.
            super(UnitJeep, self).UnitThink()

            self.UpdateGunAim()
            self.UpdateGunPose()
            self.ReportMotion()
            self.CarryRiders()
            self.UpdateSeatAims()
            self.CareThink()

            if self.chargefiretime is not None and gpGlobals.curtime >= self.chargefiretime:
                self.FireTauCharge()
            if self.chargefiretime is not None or self.manualcharge:
                self.ChargeEffects()

            if self.boostmodifier is not None:
                if gpGlobals.curtime >= self.boostendtime:
                    self.EndBoost()
                else:
                    self.RamThink()

        # ---- passengers --------------------------------------------------------------------------
        def Riders(self):
            return [handle for handle in (self.riders or []) if handle]

        def SeatPosition(self, seat):
            seats = STYLES[self.visual_style].seats
            offset = seats[min(seat, len(seats) - 1)]           # model: x = right, y = forward
            rad = math.radians(self.GetAbsAngles().y)
            forwardx, forwardy = math.cos(rad), math.sin(rad)
            origin = self.GetAbsOrigin()
            return Vector(origin.x + forwardx * offset.y + forwardy * offset.x,
                          origin.y + forwardy * offset.y - forwardx * offset.x,
                          origin.z + max(16.0, offset.z))

        def GarrisonUnit(self, unit):
            if self.riders is None:
                self.riders = [None] * self.seat_count
            handle = unit.GetHandle()
            if handle in self.riders or not self.CanGarrisonUnit(unit):
                return
            for seat, rider in enumerate(self.riders):
                if not rider:
                    break
            else:
                return
            self.riders[seat] = handle
            self.passengers = len(self.Riders())

            unit.locomotionfacingonly = True
            unit.AddSolidFlags(FSOLID_NOT_SOLID)
            unit.AddEffects(EF_NODRAW)
            if unit.activeweapon:
                unit.activeweapon.AddEffects(EF_NODRAW)
            unit.SetCanBeSeen(False)
            unit.lw_takedamage = unit.takedamage
            unit.takedamage = 0             # splash damage cannot reach them
            unit.lw_sensedistance = unit.senses.sensedistance
            unit.senses.sensedistance = unit.senses.sensedistance + 128.0
            # Auto-casting (a medic's heal, an engineer's repair) would make them hop out to do it on foot.
            unit.lw_allowautocast = unit.AllowAutoCast
            unit.AllowAutoCast = lambda: False
            unit.navigator.StopMoving()
            unit.garrisoned = True
            unit.garrisoned_building = self.GetHandle()
            unit.OnGarrisonedChanged()

            weapon = unit.activeweapon
            gun = weapon.GetModelName() if weapon else ''
            setattr(self, 'seat%d' % seat, '%s|%s' % (unit.GetModelName(), gun or ''))
            setattr(self, 'aim%d' % seat, NO_AIM)
            self.CarryRiders()

            players = list(unit.selected_by_players)
            for player in players:
                player.RemoveUnit(unit)
            recipients = CRecipientFilter()
            recipients.MakeReliable()
            for player in players:
                recipients.AddRecipient(player)
            unit.SendEvent(recipients, unit.UNIT_DESELECT)
            self.EmitSound('PropJeep.AmmoClose')

        def UnGarrisonUnit(self, unit):
            handle = unit.GetHandle()
            if not self.riders or handle not in self.riders:
                return
            seat = self.riders.index(handle)
            self.riders[seat] = None
            self.passengers = len(self.Riders())
            setattr(self, 'seat%d' % seat, '')
            setattr(self, 'aim%d' % seat, NO_AIM)

            unit.locomotionfacingonly = False
            unit.RemoveSolidFlags(FSOLID_NOT_SOLID)
            unit.RemoveEffects(EF_NODRAW)
            if unit.activeweapon:
                unit.activeweapon.RemoveEffects(EF_NODRAW)
            unit.SetCanBeSeen(True)
            unit.takedamage = unit.lw_takedamage
            unit.senses.sensedistance = unit.lw_sensedistance
            unit.AllowAutoCast = unit.lw_allowautocast
            unit.garrisoned = False
            unit.garrisoned_building = None
            unit.OnGarrisonedChanged()

            origin = self.GetAbsOrigin()
            found = UTIL_FindPosition(FindPositionInfo(origin, unit.WorldAlignMins(), unit.WorldAlignMaxs(),
                                                       80, 512))
            position = found.position if found.success else origin
            unit.SetAbsOrigin(position + Vector(0, 0, 24))
            UTIL_DropToFloor(unit, MASK_NPCSOLID)
            unit.ClearOrder(dispatchevent=True)

        def UnGarrisonAll(self):
            for handle in self.Riders():
                self.UnGarrisonUnit(handle)

        def CarryRiders(self):
            for seat, handle in enumerate(self.riders or []):
                if handle is None:
                    continue
                if not handle or not handle.IsAlive():
                    self.riders[seat] = None
                    self.passengers = len(self.Riders())
                    setattr(self, 'seat%d' % seat, '')
                    continue
                handle.SetAbsOrigin(self.SeatPosition(seat))

        def UpdateSeatAims(self):
            for seat, rider in enumerate(self.riders or []):
                yaw = NO_AIM
                enemy = self.GetEnemyForGarrisonedUnit(rider) if rider else None
                if enemy:
                    delta = enemy.GetAbsOrigin() - rider.GetAbsOrigin()
                    if delta.Length2D() <= rider.maxattackrange:
                        yaw = round(math.degrees(math.atan2(delta.y, delta.x)) / 5.0) * 5.0
                setattr(self, 'aim%d' % seat, yaw)

        def CareThink(self):
            """Medics on board heal wounded allies, engineers on board patch up the car."""
            if gpGlobals.curtime < self.nextcaretime:
                return
            self.nextcaretime = gpGlobals.curtime + CARE_INTERVAL
            riders = self.Riders()
            for rider in riders:
                abilities = rider.unitinfo.abilities.values()
                if 'construct' in abilities and self.health < self.maxhealth:
                    self.health = min(self.maxhealth, self.health + int(ENGINEER_REPAIR * CARE_INTERVAL))
                    self.EmitSound('PropJeep.AmmoClose')
                if 'heal' in abilities and rider.energy >= MEDIC_ENERGY:
                    self.HealOne(rider, riders)

        def HealOne(self, medic, riders):
            nearby = [other for other in UTIL_EntitiesInSphere(128, self.GetAbsOrigin(), MEDIC_REACH, 0)
                      if other and other.IsUnit() and not isinstance(other, UnitLWJeep)]
            wounded = [other for other in riders + nearby if NeedsHealing(medic, other)[0]]
            if not wounded:
                return
            patient = max(wounded, key=lambda other: other.maxhealth - other.health)
            patient.health = min(patient.maxhealth, patient.health + int(MEDIC_HEAL * CARE_INTERVAL))
            medic.energy = max(0, int(medic.energy - MEDIC_ENERGY * CARE_INTERVAL))
            patient.EmitSound('HealthKit.Touch')

        # ---- gun ---------------------------------------------------------------------------------
        def UpdateGunAim(self):
            """Pick the point the cannon turns to. Networked, so clients turn their copy too."""
            point = vec3_origin
            if self.chargefiretime is not None:
                if self.chargetarget:
                    point = self.chargetarget.WorldSpaceCenter()
                elif self.chargeposition is not None:
                    point = self.chargeposition
                else:
                    point = self.PlayerAimPoint()
            elif self.controllerplayer:
                point = self.PlayerAimPoint()
            else:
                enemy = self.enemy
                if enemy and (enemy.GetAbsOrigin() - self.GetAbsOrigin()).Length2D() <= self.gun_range * 1.2:
                    point = enemy.WorldSpaceCenter()
            self.gunaimpoint = point

        def GunReady(self):
            wanted = self.WantedGunAngles()
            return bool(wanted) and abs(AngleDelta(wanted[0], self.gunyaw)) <= GUN_ALIGNED

        def CanRangeAttack(self, target):
            if self.nextattacktime > gpGlobals.curtime or self.chargefiretime is not None or self.manualcharge:
                return False
            if not self.GunReady():
                return False
            tr = trace_t()
            UTIL_TraceLine(self.MuzzlePosition(), target.WorldSpaceCenter(), MASK_SHOT, self,
                           COLLISION_GROUP_NONE, tr)
            return tr.fraction == 1.0 or tr.ent == target

        def StartRangeAttack(self, enemy=None):
            if self.nextattacktime > gpGlobals.curtime or self.chargefiretime is not None or self.manualcharge:
                return False
            self.nextattacktime = gpGlobals.curtime + self.gun_interval

            # Direct control passes no enemy: shoot where the cannon points.
            if enemy is None:
                enemy = self.EnemyAlongAim()
            end = enemy.WorldSpaceCenter() if enemy and self.CannonCanReach(enemy.WorldSpaceCenter()) \
                else self.PointAlongGun(self.gun_range)
            hit, endpos, normal = self.TraceShot(end)

            self.ShotEffects(endpos, normal)
            self.DamageEnemy(hit, self.gun_damage)
            return True

        def ShotEffects(self, endpos, normal):
            self.DrawBeam(self.MuzzlePosition(), endpos, 2.4)
            te.GaussExplosion(CPVSFilter(endpos), 0.0, endpos, normal, 0)
            self.EmitSound('PropJeep.FireCannon')

        # ---- charged shot ------------------------------------------------------------------------
        def StartTauCharge(self, target=None, position=None):
            if self.chargefiretime is not None:
                return
            self.chargetarget = target
            self.chargeposition = position
            self.chargefiretime = gpGlobals.curtime + CHARGE_TIME
            self.UpdateGunAim()
            self.ChargeCannon()

        def FireTauCharge(self):
            target, position = self.chargetarget, self.chargeposition
            self.chargefiretime = None
            self.chargetarget = None
            self.chargeposition = None

            amount = min(1.0, max(0.0, (gpGlobals.curtime - self.cannonchargestarttime) / CHARGE_TIME))
            self.StopChargeSound()

            if target:
                end = target.WorldSpaceCenter()
            elif position is not None:
                end = position
            else:
                enemy = self.EnemyAlongAim()
                end = enemy.WorldSpaceCenter() if enemy else self.PointAlongAim(CHARGE_RANGE)
            if not self.CannonCanReach(end):
                end = self.PointAlongGun(CHARGE_RANGE)
            hit, endpos, normal = self.TraceShot(end)

            damage = CHARGE_DAMAGE_MIN + (CHARGE_DAMAGE_MAX - CHARGE_DAMAGE_MIN) * amount
            self.DrawBeam(self.MuzzlePosition(), endpos, 9.6)
            te.GaussExplosion(CPVSFilter(endpos), 0.0, endpos, normal, 0)
            self.DamageEnemy(hit, damage)
            for other in UTIL_EntitiesInSphere(128, endpos, CHARGE_SPLASH_RADIUS, 0):
                if other != hit:
                    self.DamageEnemy(other, damage * 0.5)
            self.EmitSound('PropJeep.FireChargedCannon')
            self.shotcount = self.shotcount + 1
            self.nextattacktime = gpGlobals.curtime + 0.75

        # The stock jeep's charge sound code crashes (missing import), so these replace it.
        def ChargeCannon(self):
            self.cannonchargestarttime = gpGlobals.curtime
            controller = CSoundEnvelopeController.GetController()
            self.sndcannoncharge = controller.SoundCreate(CPASAttenuationFilter(self), self.entindex(),
                                                          CHAN_STATIC, 'Jeep.GaussCharge', ATTN_NORM)
            if self.sndcannoncharge:
                controller.Play(self.sndcannoncharge, 1.0, 50)
                controller.SoundChangePitch(self.sndcannoncharge, 250, CHARGE_TIME)
            self.CreateChargeGlow()

        def StopChargeSound(self):
            """Ends the charge sound and glow."""
            if self.sndcannoncharge:
                CSoundEnvelopeController.GetController().SoundDestroy(self.sndcannoncharge)
                self.sndcannoncharge = None
            if self.chargeglow:
                UTIL_Remove(self.chargeglow)
            self.chargeglow = None

        def CreateChargeGlow(self):
            glow = CSprite.SpriteCreate(MUZZLE_GLOW, self.GetAbsOrigin(), False)
            if not glow:
                return
            glow.SetParent(self, self.LookupAttachment('Muzzle'))
            glow.SetLocalOrigin(vec3_origin)
            glow.SetTransparency(RenderMode_t.kRenderWorldGlow, 255, 190, 90, 255,
                                 RenderFx_t.kRenderFxNoDissipation)
            glow.SetScale(0.2)
            glow.SetGlowProxySize(16.0)
            glow.SetOwnerNumber(self.GetOwnerNumber())
            self.chargeglow = glow

        def ChargeEffects(self):
            """Glow and arcs at the muzzle that grow as the charge builds."""
            amount = Limit((gpGlobals.curtime - self.cannonchargestarttime) / CHARGE_TIME, 0.0, 1.0)
            if self.chargeglow:
                self.chargeglow.SetScale(0.25 + 0.9 * amount + random.uniform(0.0, 0.15))
            muzzle = self.MuzzlePosition()
            attachment = self.LookupAttachment('Muzzle')
            reach = 8.0 + 16.0 * amount
            for i in range(2 + int(3 * amount)):
                end = muzzle + Vector(random.uniform(-reach, reach), random.uniform(-reach, reach),
                                      random.uniform(-reach * 0.5, reach))
                beam = CBeam.BeamCreate(CRACKLE_BEAM, 1.0 + 1.5 * amount)
                beam.SetStartPos(end)
                beam.PointEntInit(end, self)
                beam.SetEndAttachment(attachment)
                beam.SetBrightness(255)
                beam.SetColor(255, 215, 120)
                beam.SetNoise(6.0)
                beam.RelinkBeam()
                beam.LiveForTime(0.12)

        # ---- ram boost ---------------------------------------------------------------------------
        def StartBoost(self):
            if self.boostmodifier is not None:
                return
            self.boostendtime = gpGlobals.curtime + BOOST_DURATION
            self.nextboosttime = gpGlobals.curtime + BOOST_COOLDOWN
            self.boosthits = []
            self.boostmodifier = self.AddSpeedModifier(BOOST_EXTRA_SPEED, apply_instantly=True)
            self.locomotion.acceleration = 14.0
            self.navigator.noavoid = True
            # Let the jeep drive through units instead of stopping against them.
            self.normalcollisiongroup = self.GetCollisionGroup()
            self.SetCollisionGroup(WARS_COLLISION_GROUP_IGNORE_ALL_UNITS)

        def EndBoost(self):
            self.RemoveSpeedModifier(self.boostmodifier, apply_instantly=True)
            self.boostmodifier = None
            self.locomotion.acceleration = 8.0
            self.navigator.noavoid = False
            self.SetCollisionGroup(self.normalcollisiongroup)

        def RamThink(self):
            velocity = self.GetAbsVelocity()
            if velocity.Length2D() < 150.0:
                return
            for other in UTIL_EntitiesInSphere(64, self.WorldSpaceCenter(), RAM_RADIUS, 0):
                if other in self.boosthits or not self.IsEnemyTarget(other):
                    continue
                self.boosthits.append(other)
                self.ramcount = self.ramcount + 1
                self.DamageEnemy(other, RAM_DAMAGE, DMG_CRUSH)
                if not getattr(other, 'isbuilding', False):
                    other.ApplyAbsVelocityImpulse(Vector(velocity.x * 0.8, velocity.y * 0.8, 250.0))
                self.EmitSound('PropJeep.AmmoClose')

        # ---- helpers -----------------------------------------------------------------------------
        def IsEnemyTarget(self, other):
            return bool(other and other != self and other.IsUnit() and other.IsAlive()
                        and self.IRelationType(other) == D_HT)

        def DamageEnemy(self, other, damage, damagetype=None):
            if self.IsEnemyTarget(other):
                other.TakeDamage(CTakeDamageInfo(self, self, damage,
                                                 DMG_SHOCK if damagetype is None else damagetype))

        def MuzzlePosition(self):
            # The stock aim code only refreshes gunorigin while there is an enemy, so read it fresh.
            index = self.LookupAttachment('Muzzle')
            if index <= 0:
                return self.GetAbsOrigin() + Vector(0, 0, 64)
            origin, angles = Vector(), QAngle()
            self.GetAttachment(index, origin, angles)
            self.gunorigin = origin
            return origin

        def PointAlongGun(self, distance):
            rad = math.radians(self.GetAbsAngles().y + self.gunyaw)
            return self.MuzzlePosition() + Vector(math.cos(rad) * distance, math.sin(rad) * distance, 0)

        def CannonCanReach(self, point):
            delta = point - self.GunBase()
            yaw = AngleDelta(math.degrees(math.atan2(delta.y, delta.x)), self.GetAbsAngles().y)
            return -self.gun_arc_right - GUN_ALIGNED <= yaw <= self.gun_arc_left + GUN_ALIGNED

        def PlayerAimPoint(self):
            enemy = self.EnemyAlongAim()
            return enemy.WorldSpaceCenter() if enemy else self.PointAlongAim(self.gun_range)

        def PointAlongAim(self, distance):
            forward = Vector()
            AngleVectors(QAngle(0, self.lookyaw, 0), forward)
            return self.MuzzlePosition() + forward * distance

        def EnemyAlongAim(self):
            """Closest enemy within 12 degrees of the direct-control aim direction."""
            muzzle = self.MuzzlePosition()
            aim = self.PointAlongAim(1.0) - muzzle
            best, bestdist = None, self.gun_range
            for other in UTIL_EntitiesInSphere(256, muzzle, self.gun_range, 0):
                if not self.IsEnemyTarget(other):
                    continue
                delta = other.WorldSpaceCenter() - muzzle
                dist = delta.Length2D()
                if dist < 1.0 or dist >= bestdist:
                    continue
                if (delta.x * aim.x + delta.y * aim.y) / dist > 0.978:
                    best, bestdist = other, dist
            return best

        def TraceShot(self, end):
            start = self.MuzzlePosition()
            direction = end - start
            length = direction.Length()
            if length > 1.0:
                end = end + direction * (32.0 / length)
            tr = trace_t()
            UTIL_TraceLine(start, end, MASK_SHOT, self, COLLISION_GROUP_NONE, tr)
            return tr.ent, tr.endpos, tr.plane.normal

        # ---- direct control ----------------------------------------------------------------------
        def ControlWeapons(self, buttons):
            charging = bool(buttons & IN_ATTACK2)
            if charging and not self.manualcharge and self.chargefiretime is None \
                    and self.nextattacktime <= gpGlobals.curtime:
                self.manualcharge = True
                self.ChargeCannon()
            elif not charging and self.manualcharge:
                self.manualcharge = False
                self.FireTauCharge()
            elif buttons & IN_ATTACK:
                self.StartRangeAttack(None)

        def OnUserLeftControl(self, player):
            self.manualcharge = False
            self.StopChargeSound()
            super(UnitLWJeep, self).OnUserLeftControl(player)

    if isclient:
        def OnDataUpdateCreated(self):
            super(UnitLWJeep, self).OnDataUpdateCreated()
            self.visual = AddVisual(self)

        def UpdateOnRemove(self):
            if self.visual:
                RemoveVisual(self.visual)
                self.visual = None
            super(UnitLWJeep, self).UpdateOnRemove()

    # ---- boarding (the same calls a garrisonable building answers) -----------------------------------
    def CanGarrisonUnit(self, unit):
        if unit == self or not self.IsAlive() or self.passengers >= self.seat_count:
            return False
        if getattr(unit, 'garrisonable', False):
            return False
        return ListAlliesOfOwnerNumber(self.GetOwnerNumber()) == ListAlliesOfOwnerNumber(unit.GetOwnerNumber())

    def GetEnemyForGarrisonedUnit(self, unit):
        """Riders aim and fire with their own weapons, as they do from a bunker."""
        enemy = unit.enemy
        return enemy if enemy and unit.attacks else None

    def OnButtonsChanged(self, buttons, buttonschanged):
        # While driving, shift is the turbo (the stock handler uses it to show the mouse cursor).
        if isserver and buttonschanged & IN_SPEED and buttons & IN_SPEED \
                and gpGlobals.curtime >= self.nextboosttime:
            self.StartBoost()


class LWJeepInfo(JeepInfo):
    name = 'unit_lw_jeep'
    cls_name = 'unit_lw_jeep'
    displayname = 'Rebel Jeep'
    description = 'Fast scout buggy with a tau cannon. Can fire a charged shot, ram enemies and carry 1 rebel.'
    image_name = 'vgui/rebels/units/unit_rebel'
    health = 500
    maxspeed = 450
    turnspeed = 250.0       # stock jeep: 6, unit default: 200
    viewdistance = 1024
    sensedistance = 1152.0
    population = 3
    abilities = {
        0: 'lwjeep_taushot',
        1: 'lwjeep_ram',
        2: 'lwvehicle_unload',
        8: 'attackmove',
        9: 'holdposition',
        10: 'patrol',
    }
    attacks = 'AttackGun'

    class AttackGun(JeepInfo.AttackRange):
        maxrange = GUN_RANGE
        attackspeed = GUN_INTERVAL
        cone = -1.0         # the cannon does the aiming, the body need not face the enemy
        damage = int(GUN_DAMAGE)

        def Attack(self, enemy, action):
            # The gun has no firing animation. Returning True would make the AI wait on one and crash.
            self.unit.StartRangeAttack(enemy)
            return False
