--[[
  Purpose: Clean two-sound Echo audio engine using one passive Blizzard proc
           alert per Seal (Solar Eclipse for Command, Missile Barrage for
           Righteousness) with Classic-safe fallbacks and a subtle rising
           musical cadence undertone.
  Deps: ns.SOUND_PATH, ns.ECHOES, PlaySoundFile, PlaySound, SOUNDKIT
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

-- One signature passive proc sound per seal profile (ordered fallback list;
-- first ID shipped in the client wins). Zero Paladin spells, zero offensive casts.
local PROFILE_PROC_IDS = {
  command = {
    568194, -- alert_dr_eclipsesolar (golden solar proc surge)
    569064, -- alert_ma_hotstreak (fiery proc fallback)
    569649, -- clearcasting_impact_chest (Classic-guaranteed proc fallback)
  },
  righteousness = {
    568341, -- alert_ma_arcanemissles (Missile Barrage Arcane Mage proc)
    568632, -- alert_dr_eclipselunar (celestial azure proc fallback)
    568922, -- alert_dr_clearcasting (proc fallback)
    568844, -- arcanepower_state_chest (Classic-guaranteed Arcane fallback)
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
  local kit = SOUNDKIT.UI_POWER_AURA_GENERIC or SOUNDKIT.IG_SPELLBOOK_OPEN
  if cue == "unleash" then
    kit = SOUNDKIT.UI_EPICLOOT_TOAST or SOUNDKIT.UI_POWER_AURA_GENERIC or kit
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

function Audio.Preview(cue, profile, cfg)
  local soundCfg = cfg and cfg.sound
  if not soundCfg then
    return
  end
  profile = (profile == "righteousness") and "righteousness" or "command"
  local channel = channelOf(cfg)
  local ids = PROFILE_PROC_IDS[profile] or PROFILE_PROC_IDS.command

  local played = playFirstFileID(ids, channel)
  if soundCfg.mode ~= "blizzard" then
    playCadenceTone(cue, profile, channel)
  end
  if not played then
    playSoundKitFallback(cue, channel)
  end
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
