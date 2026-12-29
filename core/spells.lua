--[[
  Purpose: Spell catalog, Echo/Seal metadata, color palettes, and default DB schema.
  Deps: none
  Public: ns.UNSEALED_WRATH_SPELL_ID, ns.ECHO_ORDER, ns.ECHOES,
          ns.DEFAULTS, ns.GetEchoSpellIDs(key, db), ns.CopyDefaults(dst, src)
]]

local addonName, ns = ...
ns = ns or {}

ns.ADDON_NAME = addonName or "ShadowOfRetribution"
ns.DISPLAY_NAME = "Shadow of Retribution"
ns.MEDIA_PATH = "Interface\\AddOns\\" .. ns.ADDON_NAME .. "\\media\\"
ns.SOUND_PATH = ns.MEDIA_PATH .. "sounds\\"

-- WoW Forever Retribution 31-point capstone talent & baseline Judgement cast.
ns.UNSEALED_WRATH_SPELL_ID = 1310735
ns.JUDGEMENT_SPELL_ID = 20271
ns.MAX_STACKS = 3

-- Deterministic display priority order when assigning slots.
ns.ECHO_ORDER = {
  "command",
  "righteousness",
  "fury",
  "justice",
  "light",
  "wisdom",
  "crusader",
}

-- Known Forever Echo buff spell IDs come from published Forever Aura/Wago data.
-- IDs left empty use localized name lookup and can be overridden via db.customEchoIDs
-- after running /sor probe in-game.
ns.ECHOES = {
  command = {
    key = "command",
    name = "Echo of Command",
    shortLabel = "SoC",
    spellIDs = { 1311703 },
    sealName = "Seal of Command",
    sealSpellIDs = { 20375, 20915, 20918, 20919, 20920, 29385 },
    defaultSide = "left",
    priority = 100,
    soundProfile = "command",
    -- Solar gold & molten amber.
    color = { 1.00, 0.72, 0.16 },
    coreColor = { 1.00, 0.96, 0.76 },
    accentColor = { 1.00, 0.45, 0.08 },
    pipColor = { 1.00, 0.84, 0.28 },
  },
  righteousness = {
    key = "righteousness",
    name = "Echo of Righteousness",
    shortLabel = "SoR",
    spellIDs = { 1311704 },
    sealName = "Seal of Righteousness",
    sealSpellIDs = { 21084, 20154, 20287, 20288, 20289, 20290, 20291, 20292, 20293, 25742, 27155 },
    defaultSide = "right",
    priority = 95,
    soundProfile = "righteousness",
    -- Celestial pale-blue & holy white-gold.
    color = { 0.56, 0.85, 1.00 },
    coreColor = { 0.96, 0.99, 1.00 },
    accentColor = { 1.00, 0.88, 0.44 },
    pipColor = { 0.76, 0.94, 1.00 },
  },
  fury = {
    key = "fury",
    name = "Echo of Fury",
    shortLabel = "SoF",
    spellIDs = { 1311701 },
    sealName = "Seal of Fury",
    sealSpellIDs = {},
    defaultSide = "left",
    priority = 80,
    soundProfile = "command",
    -- Fiery crimson-gold.
    color = { 1.00, 0.34, 0.16 },
    coreColor = { 1.00, 0.89, 0.68 },
    accentColor = { 0.95, 0.14, 0.10 },
    pipColor = { 1.00, 0.54, 0.24 },
  },
  justice = {
    key = "justice",
    name = "Echo of Justice",
    shortLabel = "SoJ",
    spellIDs = { 1311705 },
    sealName = "Seal of Justice",
    sealSpellIDs = { 20164 },
    defaultSide = "right",
    priority = 75,
    soundProfile = "righteousness",
    -- Radiant ivory-amber.
    color = { 1.00, 0.84, 0.46 },
    coreColor = { 1.00, 0.98, 0.90 },
    accentColor = { 0.86, 0.60, 0.18 },
    pipColor = { 1.00, 0.90, 0.62 },
  },
  light = {
    key = "light",
    name = "Echo of Light",
    shortLabel = "SoL",
    spellIDs = {},
    sealName = "Seal of Light",
    sealSpellIDs = { 20165, 20347, 20348, 20349 },
    defaultSide = "right",
    priority = 70,
    soundProfile = "righteousness",
    -- Luminous emerald-gold.
    color = { 0.42, 0.96, 0.64 },
    coreColor = { 0.92, 1.00, 0.94 },
    accentColor = { 0.98, 0.88, 0.44 },
    pipColor = { 0.62, 1.00, 0.78 },
  },
  wisdom = {
    key = "wisdom",
    name = "Echo of Wisdom",
    shortLabel = "SoW",
    spellIDs = {},
    sealName = "Seal of Wisdom",
    sealSpellIDs = { 20166, 20356, 20357 },
    defaultSide = "right",
    priority = 65,
    soundProfile = "righteousness",
    -- Sapphire-silver.
    color = { 0.36, 0.66, 1.00 },
    coreColor = { 0.90, 0.96, 1.00 },
    accentColor = { 0.74, 0.90, 1.00 },
    pipColor = { 0.60, 0.82, 1.00 },
  },
  crusader = {
    key = "crusader",
    name = "Echo of the Crusader",
    shortLabel = "SotC",
    spellIDs = {},
    sealName = "Seal of the Crusader",
    sealSpellIDs = { 21082, 20162, 20305, 20306, 20307, 20308 },
    judgementDebuffName = "Judgement of the Crusader",
    judgementDebuffIDs = { 21183, 20188, 20300, 20301, 20302, 20303, 27159 },
    defaultSide = "left",
    priority = 60,
    soundProfile = "command",
    -- Warm rose-gold.
    color = { 1.00, 0.56, 0.48 },
    coreColor = { 1.00, 0.94, 0.90 },
    accentColor = { 1.00, 0.74, 0.26 },
    pipColor = { 1.00, 0.72, 0.58 },
  },
}

ns.DEFAULTS = {
  enabled = true,
  scale = 1.0,
  spacing = 175,        -- Horizontal offset from screen center per side.
  offsetY = 12,         -- Vertical offset from screen center.
  alpha = 0.95,
  glowIntensity = 1.0,  -- Multiplier on arc flare and additive glow.
  particleDensity = 1.0,-- 0.0 to 2.0 multiplier on spark spawn rate.
  showPips = true,
  showTimer = false,    -- Pure SAO default; optional numeric countdown.
  showSwapCue = true,   -- Pulse/tint shift when 3 stacks ready to swap or unleash.
  showSwapBackCue = true, -- Reminder after 1-swing cash-in to swap back to primary seal.
  showMissingSeal = true, -- In-combat warning when no Paladin Seal buff is active.
  showCrusaderSwap = true, -- Reminder for Ret & Prot to swap seals once Crusader is judged.
  showUnleashBurst = true,
  showOutsideCombat = true,
  paladinOnly = true,
  sound = {
    enabled = true,
    channel = "SFX",
    mode = "custom",    -- "custom" (.ogg files) or "blizzard" (built-in SoundKit fallback)
    stack1 = true,
    stack2 = true,
    stack3 = true,
    unleash = true,
    distinctTimbre = true, -- Warmer bell for Command/left, brighter chime for Righteousness/right.
  },
  sideMap = {
    command = "left",
    righteousness = "right",
    fury = "left",
    justice = "right",
    light = "right",
    wisdom = "right",
    crusader = "left",
  },
  customEchoIDs = {},
}

function ns.GetEchoSpellIDs(key, db)
  local meta = ns.ECHOES[key]
  if not meta then
    return {}
  end
  local out = {}
  local custom = db and db.customEchoIDs and db.customEchoIDs[key]
  if type(custom) == "number" and custom > 0 then
    out[#out + 1] = custom
  elseif type(custom) == "table" then
    for i = 1, #custom do
      if type(custom[i]) == "number" and custom[i] > 0 then
        out[#out + 1] = custom[i]
      end
    end
  end
  for i = 1, #meta.spellIDs do
    local id = meta.spellIDs[i]
    local dup = false
    for j = 1, #out do
      if out[j] == id then
        dup = true
        break
      end
    end
    if not dup then
      out[#out + 1] = id
    end
  end
  return out
end

function ns.CopyDefaults(dst, src)
  if type(dst) ~= "table" then
    dst = {}
  end
  for k, v in pairs(src) do
    if type(v) == "table" then
      dst[k] = ns.CopyDefaults(dst[k], v)
    elseif dst[k] == nil then
      dst[k] = v
    end
  end
  return dst
end

function ns.DeepCopy(src)
  if type(src) ~= "table" then
    return src
  end
  local out = {}
  for k, v in pairs(src) do
    out[k] = ns.DeepCopy(v)
  end
  return out
end
