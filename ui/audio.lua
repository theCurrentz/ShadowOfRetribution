--[[
  Purpose: Hybrid sound engine layering built-in WoW spell sounds (FileDataIDs
           for Holy surges, Arcane procs, and Lightning/Elemental grit) with a
           subtle escalating musical cadence undertone.
  Deps: ns.SOUND_PATH, ns.ECHOES, PlaySoundFile, PlaySound, SOUNDKIT, C_Timer
  Public: ns.Audio.PlayStack(stacks, echoKey, cfg),
          ns.Audio.PlayUnleash(echoKey, wasMax, cfg),
          ns.Audio.Preview(cue, profile, cfg)
]]

local addonName, ns = ...
ns = ns or {}

local Audio = {}
ns.Audio = Audio

local lastPlayTime = {}
local MIN_GAP = 0.08

-- Ordered FileDataID fallback lists per layer. First ID that plays in the
-- client wins (WoW Forever 1.60.1 falls through cleanly if a newer ID is absent).
local GAME_SOUNDS = {
  command = {
    stack_1 = {
      primary = { 569084, 569768 }, -- lightningshieldimpact -> holyimpactddlow
    },
    stack_2 = {
      primary = { 568516, 569084 }, -- lightningboltimpact -> lightningshieldimpact
      secondary = { 569769, 568504 }, -- holyimpactddmedium -> sealofcrusader_impact
      delay = 0.030,
    },
    stack_3 = {
      primary = { 568194, 568534, 569771 }, -- alert_dr_eclipsesolar -> priest_powerinfusion1 -> holyimpactddhigh
      secondary = { 568555, 568102, 568516 }, -- calllightning -> chainlightning_fel_impact -> lightningboltimpact
      delay = 0.035,
    },
    unleash = {
      primary = { 568175, 567966, 569770 }, -- avengingwrath_impact_base -> holy_impactdd_uber_chest -> holyimpactdduber
      secondary = { 568618, 568049, 569222 }, -- exorcism -> shaman_thunder -> thunderclap
      delay = 0.045,
    },
  },
  righteousness = {
    stack_1 = {
      primary = { 568736, 569084 }, -- purge -> lightningshieldimpact
    },
    stack_2 = {
      primary = { 568149, 568516 }, -- mage_arcanebarrage_impact1 -> lightningboltimpact
      secondary = { 569649, 569769 }, -- clearcasting_impact_chest -> holyimpactddmedium
      delay = 0.030,
    },
    stack_3 = {
      primary = { 568341, 568632, 568534 }, -- alert_ma_arcanemissles (Missile Barrage) -> alert_dr_eclipselunar -> powerinfusion
      secondary = { 568555, 568516 }, -- calllightning -> lightningboltimpact
      delay = 0.035,
    },
    unleash = {
      primary = { 568102, 568049, 568555 }, -- chainlightning_fel_impact -> shaman_thunder -> calllightning
      secondary = { 567966, 568008, 569770 }, -- holy_impactdd_uber_chest -> starfireimpact -> holyimpactdduber
      delay = 0.045,
    },
  },
}

local function resolveProfile(echoKey, cfg)
  if cfg and cfg.sound and cfg.sound.distinctTimbre == false then
    return "command"
  end
  local meta = ns.ECHOES and ns.ECHOES[echoKey]
  if meta and meta.soundProfile == "righteousness" then
    return "righteousness"
  end
  return "command"
end

local function channelOf(cfg)
  local ch = cfg and cfg.sound and cfg.sound.channel
  if ch == "Master" or ch == "SFX" or ch == "Ambience" or ch == "Dialog" then
    return ch
  end
  return "SFX"
end

local function shouldThrottle(key, isHighPriority)
  local now = (type(GetTime) == "function") and GetTime() or nil
  if not now then
    return false
  end
  local prev = lastPlayTime[key]
  if not isHighPriority and prev and (now - prev) < MIN_GAP then
    return true
  end
  lastPlayTime[key] = now
  return false
end

local function playSoundKitFallback(cue, channel)
  if type(PlaySound) ~= "function" or not SOUNDKIT then
    return false
  end
  local kit = nil
  if cue == "stack_1" then
    kit = SOUNDKIT.IG_SPELLBOOK_OPEN or SOUNDKIT.PUT_DOWN_RING
  elseif cue == "stack_2" then
    kit = SOUNDKIT.UI_BONUS_LOOT_ROLL_START or SOUNDKIT.IG_MAINMENU_OPTION_CHECKBOX_ON
  elseif cue == "stack_3" then
    kit = SOUNDKIT.UI_POWER_AURA_GENERIC or SOUNDKIT.RAID_WARNING
  elseif cue == "unleash" then
    kit = SOUNDKIT.UI_EPICLOOT_TOAST or SOUNDKIT.LEVEL_UP_CHIME or SOUNDKIT.UI_POWER_AURA_GENERIC
  end
  if kit then
    local ok = pcall(PlaySound, kit, channel)
    return ok
  end
  return false
end

local function playFirstFileID(ids, channel)
  if type(PlaySoundFile) ~= "function" or not ids then
    return false
  end
  for i = 1, #ids do
    local ok, willPlay = pcall(PlaySoundFile, ids[i], channel)
    if ok and willPlay ~= false then
      return true
    end
  end
  return false
end

local function playCadenceTone(cue, profile, channel)
  if type(PlaySoundFile) ~= "function" or not ns.SOUND_PATH then
    return false
  end
  local path = ns.SOUND_PATH .. cue .. "_" .. profile .. ".ogg"
  local ok, willPlay = pcall(PlaySoundFile, path, channel)
  return ok and willPlay ~= false
end

local function playGameCue(cue, profile, channel, withCadence)
  local profTable = GAME_SOUNDS[profile] or GAME_SOUNDS.command
  local spec = profTable and profTable[cue]
  local playedAny = false

  if spec then
    if playFirstFileID(spec.primary, channel) then
      playedAny = true
    end
    if spec.secondary then
      local delay = spec.delay or 0
      if delay > 0 and C_Timer and type(C_Timer.After) == "function" then
        local secIDs = spec.secondary
        C_Timer.After(delay, function()
          playFirstFileID(secIDs, channel)
        end)
      else
        if playFirstFileID(spec.secondary, channel) then
          playedAny = true
        end
      end
    end
  end

  if withCadence then
    playCadenceTone(cue, profile, channel)
  end

  if not playedAny then
    playSoundKitFallback(cue, channel)
  end
end

function Audio.Preview(cue, profile, cfg)
  local soundCfg = cfg and cfg.sound
  if not soundCfg then
    return
  end
  profile = (profile == "righteousness") and "righteousness" or "command"
  local channel = channelOf(cfg)
  local withCadence = (soundCfg.mode ~= "blizzard")
  playGameCue(cue, profile, channel, withCadence)
end

function Audio.PlayStack(stacks, echoKey, cfg)
  local soundCfg = cfg and cfg.sound
  if not soundCfg or not soundCfg.enabled then
    return
  end
  local cue = nil
  local highPriority = false
  if stacks >= 3 then
    if not soundCfg.stack3 then
      return
    end
    cue = "stack_3"
    highPriority = true
  elseif stacks == 2 then
    if not soundCfg.stack2 then
      return
    end
    cue = "stack_2"
  elseif stacks == 1 then
    if not soundCfg.stack1 then
      return
    end
    cue = "stack_1"
  end
  if not cue then
    return
  end
  local profile = resolveProfile(echoKey, cfg)
  if shouldThrottle(cue .. "_" .. profile, highPriority) then
    return
  end
  Audio.Preview(cue, profile, cfg)
end

function Audio.PlayUnleash(echoKey, wasMax, cfg)
  local soundCfg = cfg and cfg.sound
  if not soundCfg or not soundCfg.enabled or not soundCfg.unleash then
    return
  end
  local profile = resolveProfile(echoKey, cfg)
  if shouldThrottle("unleash_" .. profile, wasMax == true) then
    return
  end
  Audio.Preview("unleash", profile, cfg)
end
