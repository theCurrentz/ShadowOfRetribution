--[[
  Purpose: Pure stack transition and slot-assignment state machine for Unsealed Wrath.
           Zero WoW API calls so it runs standalone under `lua tests/logic_spec.lua`.
  Deps: ns.ECHO_ORDER, ns.ECHOES, ns.MAX_STACKS
  Public: ns.Logic.NewState(), ns.Logic.Step(state, snapshot, sideMap, now)
]]

local addonName, ns = ...
ns = ns or {}

local Logic = {}
ns.Logic = Logic

local MAX_STACKS = ns.MAX_STACKS or 3
local EXPIRE_GRACE = 0.40 -- Seconds before expirationTime still treated as natural expiry.

function Logic.NewState()
  return {
    echoes = {},    -- [echoKey] = { stacks, duration, expirationTime, side }
    sides = { left = nil, right = nil },
    activeSealKey = nil,
    wasSecret = false,
  }
end

local function echoPriority(key)
  local meta = ns.ECHOES and ns.ECHOES[key]
  if meta and type(meta.priority) == "number" then
    return meta.priority
  end
  return 0
end

local function preferredSide(key, sideMap)
  local mapped = sideMap and sideMap[key]
  if mapped == "left" or mapped == "right" then
    return mapped
  end
  local meta = ns.ECHOES and ns.ECHOES[key]
  if meta and (meta.defaultSide == "left" or meta.defaultSide == "right") then
    return meta.defaultSide
  end
  return "left"
end

local function compareCandidate(a, b)
  if a.stacks ~= b.stacks then
    return a.stacks > b.stacks
  end
  if a.expirationTime ~= b.expirationTime then
    return a.expirationTime > b.expirationTime
  end
  return a.priority > b.priority
end

local function oppositeSide(side)
  if side == "left" then
    return "right"
  end
  return "left"
end

-- Assign up to two active Echoes across left/right slots without hiding a second Echo
-- when both prefer the same side.
function Logic.AssignSides(activeEchoes, sideMap, prevSides)
  local candidates = {}
  local order = ns.ECHO_ORDER or {}
  local seen = {}

  for i = 1, #order do
    local key = order[i]
    local data = activeEchoes[key]
    if data and type(data.stacks) == "number" and data.stacks > 0 then
      seen[key] = true
      candidates[#candidates + 1] = {
        key = key,
        stacks = data.stacks,
        duration = data.duration or 0,
        expirationTime = data.expirationTime or 0,
        priority = echoPriority(key),
        pref = preferredSide(key, sideMap),
        prevSide = prevSides and (
          prevSides.left == key and "left"
          or (prevSides.right == key and "right" or nil)
        ) or nil,
      }
    end
  end

  for key, data in pairs(activeEchoes) do
    if not seen[key] and data and type(data.stacks) == "number" and data.stacks > 0 then
      candidates[#candidates + 1] = {
        key = key,
        stacks = data.stacks,
        duration = data.duration or 0,
        expirationTime = data.expirationTime or 0,
        priority = echoPriority(key),
        pref = preferredSide(key, sideMap),
        prevSide = nil,
      }
    end
  end

  table.sort(candidates, compareCandidate)

  local result = { left = nil, right = nil }
  local function place(cand, side)
    result[side] = cand.key
  end

  if #candidates == 1 then
    local c = candidates[1]
    place(c, c.pref)
  elseif #candidates >= 2 then
    local c1, c2 = candidates[1], candidates[2]
    if c1.pref ~= c2.pref then
      place(c1, c1.pref)
      place(c2, c2.pref)
    elseif c1.prevSide and c1.prevSide ~= c2.prevSide then
      place(c1, c1.prevSide)
      place(c2, oppositeSide(c1.prevSide))
    else
      place(c1, c1.pref)
      place(c2, oppositeSide(c1.pref))
    end
  end

  return result
end

local function computeSwapState(echoKey, stacks, activeSealKey)
  if stacks < MAX_STACKS then
    return "none"
  end
  if not activeSealKey then
    return "swap_seal"
  end
  if activeSealKey == echoKey then
    return "swap_seal"
  end
  return "swing_unleash"
end

local function makeSlot(echoKey, data, side, activeSealKey)
  if not echoKey or not data or data.stacks <= 0 then
    return nil
  end
  return {
    key = echoKey,
    side = side,
    stacks = data.stacks,
    maxStacks = MAX_STACKS,
    duration = data.duration or 0,
    expirationTime = data.expirationTime or 0,
    isMax = data.stacks >= MAX_STACKS,
    swapState = computeSwapState(echoKey, data.stacks, activeSealKey),
    isActiveSeal = (activeSealKey ~= nil and activeSealKey == echoKey),
  }
end

-- Advance state using a plain snapshot table:
--   snapshot = {
--     secret = bool,
--     activeSealKey = string|nil,
--     echoes = { [key] = { stacks = n, duration = d, expirationTime = exp } }
--   }
-- Returns: leftSlot, rightSlot, events
function Logic.Step(state, snapshot, sideMap, now)
  local events = {}
  snapshot = snapshot or {}
  now = type(now) == "number" and now or 0

  -- If Forever marks auras secret, clear visuals silently without firing fake
  -- unleash bursts or sounds.
  if snapshot.secret then
    state.echoes = {}
    state.sides = { left = nil, right = nil }
    state.activeSealKey = nil
    if not state.wasSecret then
      state.wasSecret = true
      events[#events + 1] = { type = "secret_enter" }
    end
    return nil, nil, events
  end

  if state.wasSecret then
    state.wasSecret = false
    events[#events + 1] = { type = "secret_exit" }
  end

  local incoming = snapshot.echoes or {}
  local sanitized = {}
  for key, data in pairs(incoming) do
    if type(data) == "table" and type(data.stacks) == "number" and data.stacks > 0 then
      local clamped = data.stacks
      if clamped > MAX_STACKS then
        clamped = MAX_STACKS
      end
      sanitized[key] = {
        stacks = clamped,
        duration = type(data.duration) == "number" and data.duration or 0,
        expirationTime = type(data.expirationTime) == "number" and data.expirationTime or 0,
      }
    end
  end

  local prevSides = state.sides
  local newSides = Logic.AssignSides(sanitized, sideMap, prevSides)

  local function sideFor(key, sides)
    if sides.left == key then
      return "left"
    end
    if sides.right == key then
      return "right"
    end
    return preferredSide(key, sideMap)
  end

  local prevEchoes = state.echoes
  local checked = {}

  -- Gains & updates
  for key, curr in pairs(sanitized) do
    checked[key] = true
    local prev = prevEchoes[key]
    local prevStacks = prev and prev.stacks or 0
    local side = sideFor(key, newSides)
    if curr.stacks > prevStacks then
      events[#events + 1] = {
        type = "stack_gain",
        echoKey = key,
        side = side,
        prev = prevStacks,
        stacks = curr.stacks,
        isMax = curr.stacks >= MAX_STACKS,
      }
    elseif curr.stacks < prevStacks then
      -- Rare partial drop (not standard in UW, handle cleanly).
      events[#events + 1] = {
        type = "stack_drop",
        echoKey = key,
        side = side,
        prev = prevStacks,
        stacks = curr.stacks,
      }
    end
    curr.side = side
  end

  -- Consumes / expiries
  for key, prev in pairs(prevEchoes) do
    if not checked[key] and prev and prev.stacks > 0 then
      local side = prev.side or sideFor(key, prevSides)
      local exp = type(prev.expirationTime) == "number" and prev.expirationTime or 0
      local expired = (exp > 0 and now > 0 and now >= (exp - EXPIRE_GRACE))
      if expired then
        events[#events + 1] = {
          type = "expire",
          echoKey = key,
          side = side,
          prev = prev.stacks,
        }
      else
        events[#events + 1] = {
          type = "unleash",
          echoKey = key,
          side = side,
          prev = prev.stacks,
          wasMax = prev.stacks >= MAX_STACKS,
        }
      end
    end
  end

  state.echoes = sanitized
  state.sides = newSides
  state.activeSealKey = snapshot.activeSealKey

  local leftSlot = makeSlot(newSides.left, sanitized[newSides.left], "left", snapshot.activeSealKey)
  local rightSlot = makeSlot(newSides.right, sanitized[newSides.right], "right", snapshot.activeSealKey)
  return leftSlot, rightSlot, events
end
