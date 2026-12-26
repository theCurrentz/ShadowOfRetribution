--[[
  Purpose: Holy magic sound engine with custom OGG cues, distinct per-seal timbres,
           built-in WoW SoundKit fallback, channel selector, and anti-spam throttle.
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

local function playBlizzardCue(cue, channel)
  if type(PlaySound) ~= "function" then
    return false
  end
  local kit = nil
  if SOUNDKIT then
    if cue == "stack_1" then
      kit = SOUNDKIT.IG_SPELLBOOK_OPEN or SOUNDKIT.PUT_DOWN_RING
    elseif cue == "stack_2" then
      kit = SOUNDKIT.UI_BONUS_LOOT_ROLL_START or SOUNDKIT.IG_MAINMENU_OPTION_CHECKBOX_ON
    elseif cue == "stack_3" then
      kit = SOUNDKIT.UI_POWER_AURA_GENERIC or SOUNDKIT.RAID_WARNING
    elseif cue == "unleash" then
      kit = SOUNDKIT.UI_EPICLOOT_TOAST or SOUNDKIT.LEVEL_UP_CHIME or SOUNDKIT.UI_POWER_AURA_GENERIC
    end
  end
  if kit then
    local ok = pcall(PlaySound, kit, channel)
    return ok
  end
  return false
end

local function playCustomFile(cue, profile, channel)
  if type(PlaySoundFile) ~= "function" then
    return false
  end
  local filename = cue .. "_" .. profile .. ".ogg"
  local path = ns.SOUND_PATH .. filename
  local ok, willPlay = pcall(PlaySoundFile, path, channel)
  if ok and willPlay ~= false then
    return true
  end
  -- Fallback to built-in SoundKit if client refuses the file.
  return playBlizzardCue(cue, channel)
end

function Audio.Preview(cue, profile, cfg)
  local soundCfg = cfg and cfg.sound
  if not soundCfg then
    return
  end
  profile = (profile == "righteousness") and "righteousness" or "command"
  local channel = channelOf(cfg)
  if soundCfg.mode == "blizzard" then
    playBlizzardCue(cue, channel)
  else
    playCustomFile(cue, profile, channel)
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
