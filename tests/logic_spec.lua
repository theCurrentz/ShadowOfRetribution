-- Unit tests for Shadow of Retribution pure stack & slot state machine.
-- Run: lua tests/logic_spec.lua

local root = (arg and arg[0] or ""):match("^(.*)tests[/\\]") or ""
local ns = {}

assert(loadfile(root .. "core/spells.lua"))("ShadowOfRetribution", ns)
assert(loadfile(root .. "core/logic.lua"))("ShadowOfRetribution", ns)

local Logic = ns.Logic
local sideMap = ns.DEFAULTS.sideMap

local function findEvent(events, evType, echoKey)
  for i = 1, #events do
    local e = events[i]
    if e.type == evType and (echoKey == nil or e.echoKey == echoKey) then
      return e
    end
  end
  return nil
end

-- 1. Empty start stays quiet
local st = Logic.NewState()
local left, right, ev = Logic.Step(st, { secret = false, echoes = {} }, sideMap, 10)
assert(left == nil and right == nil and #ev == 0, "empty state yields no slots or events")

-- 2. Command stacks 0 -> 1 -> 2 -> 3 on left arc
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "command",
  echoes = { command = { stacks = 1, duration = 15, expirationTime = 25 } },
}, sideMap, 10)
assert(left and left.key == "command" and left.stacks == 1 and not left.isMax, "command 1 stack on left")
assert(right == nil, "right remains empty")
assert(findEvent(ev, "stack_gain", "command").stacks == 1, "emits stack_gain 1")

left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "command",
  echoes = { command = { stacks = 2, duration = 15, expirationTime = 27 } },
}, sideMap, 12)
assert(left.stacks == 2 and left.swapState == "none", "command 2 stacks not ready to swap")
assert(findEvent(ev, "stack_gain", "command").isMax == false, "stack 2 is not max")

left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "command",
  echoes = { command = { stacks = 3, duration = 15, expirationTime = 29 } },
}, sideMap, 14)
assert(left.stacks == 3 and left.isMax, "command 3 stacks is max")
assert(left.swapState == "swap_seal", "same active seal prompts swap_seal")
local maxEv = findEvent(ev, "stack_gain", "command")
assert(maxEv and maxEv.isMax == true and maxEv.stacks == 3, "emits max stack_gain")

-- 3. Swapping seal to Righteousness flips swapState -> swing_unleash!
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "righteousness",
  echoes = { command = { stacks = 3, duration = 15, expirationTime = 29 } },
}, sideMap, 15)
assert(left.swapState == "swing_unleash", "swapped seal while 3 stacks held prompts swing_unleash")
assert(#ev == 0, "seal swap alone without stack change emits no gain/unleash")

-- 4. Consuming Command early triggers unleash burst event (not expire)
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "righteousness",
  echoes = { righteousness = { stacks = 1, duration = 15, expirationTime = 31 } },
}, sideMap, 16)
assert(left == nil, "command cleared after unleash")
assert(right and right.key == "righteousness" and right.stacks == 1, "righteousness 1 stack on right")
local unl = findEvent(ev, "unleash", "command")
assert(unl and unl.side == "left" and unl.wasMax == true and unl.prev == 3, "early drop emits unleash with wasMax=true")
assert(findEvent(ev, "stack_gain", "righteousness").side == "right", "emits stack_gain on right")

-- 5. Natural expiration near expirationTime emits expire (not unleash)
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "righteousness",
  echoes = {},
}, sideMap, 30.85)
assert(findEvent(ev, "expire", "righteousness") ~= nil, "drop near expiration emits expire")
assert(findEvent(ev, "unleash", "righteousness") == nil, "natural expire must NOT emit unleash")

-- 6. Two Echoes preferring same side overflow cleanly instead of hiding one
st = Logic.NewState()
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "fury",
  echoes = {
    command = { stacks = 3, duration = 15, expirationTime = 40 },
    fury = { stacks = 1, duration = 15, expirationTime = 42 },
  },
}, sideMap, 30)
assert(left ~= nil and right ~= nil, "two left-preferred echoes still occupy both slots")
assert(left.key == "command", "higher-stack command keeps preferred left slot")
assert(right.key == "fury", "lower-stack fury overflows cleanly to right slot")

-- 7. Secret aura snapshot hides silently without firing fake unleash!
left, right, ev = Logic.Step(st, { secret = true, echoes = {} }, sideMap, 31)
assert(left == nil and right == nil, "secret clears both slots")
assert(findEvent(ev, "secret_enter") ~= nil, "emits secret_enter once")
assert(findEvent(ev, "unleash") == nil, "secret snapshot MUST NOT emit fake unleash")
assert(findEvent(ev, "expire") == nil, "secret snapshot MUST NOT emit fake expire")

-- 8. Subsequent secret tick does not spam secret_enter
left, right, ev = Logic.Step(st, { secret = true, echoes = {} }, sideMap, 32)
assert(#ev == 0, "repeated secret state emits nothing")

-- 9. Exiting secret with stacks present resumes cleanly
left, right, ev = Logic.Step(st, {
  secret = false,
  activeSealKey = "command",
  echoes = { command = { stacks = 2, duration = 15, expirationTime = 50 } },
}, sideMap, 35)
assert(findEvent(ev, "secret_exit") ~= nil, "emits secret_exit")
assert(left and left.key == "command" and left.stacks == 2, "resumes tracking after secret exits")

-- 10. Custom side map flips Command right & Righteousness left
local flippedMap = { command = "right", righteousness = "left" }
st = Logic.NewState()
left, right = Logic.Step(st, {
  secret = false,
  activeSealKey = "command",
  echoes = {
    command = { stacks = 2, duration = 15, expirationTime = 50 },
    righteousness = { stacks = 1, duration = 15, expirationTime = 52 },
  },
}, flippedMap, 40)
assert(left.key == "righteousness" and right.key == "command", "custom side map honoured")

-- 11. Custom Echo spell IDs prepend cleanly without duplicating defaults
local db = { customEchoIDs = { command = 9999999, light = 8888888 } }
local cmdIDs = ns.GetEchoSpellIDs("command", db)
assert(cmdIDs[1] == 9999999 and cmdIDs[2] == 1311703, "custom ID prepends ahead of shipped ID")
local lightIDs = ns.GetEchoSpellIDs("light", db)
assert(lightIDs[1] == 8888888, "custom ID populates unconfirmed Echo")

-- 12. CopyDefaults preserves saved overrides
local saved = { spacing = 220, sound = { enabled = false } }
local merged = ns.CopyDefaults(saved, ns.DEFAULTS)
assert(merged.spacing == 220, "preserves scalar override")
assert(merged.sound.enabled == false, "preserves nested false override")
assert(merged.sound.stack3 == true, "fills missing nested defaults")
assert(merged.scale == ns.DEFAULTS.scale, "fills missing scalar default")

-- 13. Stacks above MAX_STACKS clamp safely to 3
st = Logic.NewState()
left = Logic.Step(st, {
  secret = false,
  echoes = { command = { stacks = 5, duration = 15, expirationTime = 60 } },
}, sideMap, 50)
assert(left.stacks == 3 and left.isMax == true, "clamps stacks above 3 safely")

-- 14. Tracker treats nil (absent) auras as absent, NOT secret
assert(loadfile(root .. "core/tracker.lua"))("ShadowOfRetribution", ns)
local Tracker = ns.Tracker
_G.C_Secrets = { ShouldAurasBeSecret = function() return false end }
_G.issecretvalue = function(v) return type(v) == "table" and v.__secret == true end
_G.issecrettable = function(t) return type(t) == "table" and t.__secretTable == true end
_G.C_UnitAuras = {
  GetPlayerAuraBySpellID = function(id)
    if id == 1311703 then
      return { applications = 2, duration = 15, expirationTime = 115, spellId = 1311703, name = "Echo of Command" }
    end
    return nil
  end,
  GetAuraDataBySpellName = function() return nil end,
}

local snap = Tracker.ReadSnapshot(ns.DEFAULTS)
assert(snap.secret == false, "absent sibling Echoes must NOT trigger secret=true")
assert(snap.echoes.command and snap.echoes.command.stacks == 2, "reads active Echo of Command stacks")
assert(snap.echoes.righteousness == nil, "absent Echo of Righteousness stays nil")

-- 15. Tracker still reports secret=true when a real secret table/value appears
_G.C_UnitAuras.GetPlayerAuraBySpellID = function(id)
  if id == 1311703 then
    return { __secretTable = true }
  end
  return nil
end
local secretSnap = Tracker.ReadSnapshot(ns.DEFAULTS)
assert(secretSnap.secret == true, "secret aura table triggers secret=true")

_G.C_UnitAuras.GetPlayerAuraBySpellID = function(id)
  if id == 1311703 then
    return { applications = { __secret = true }, duration = 15, expirationTime = 115 }
  end
  return nil
end
local secretFieldSnap = Tracker.ReadSnapshot(ns.DEFAULTS)
assert(secretFieldSnap.secret == true, "secret applications field triggers secret=true")

print("logic_spec OK")
