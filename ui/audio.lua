--[[
  Purpose: Plays Blizzard's Missile Barrage proc sound (FileDataID 568341, with
           Classic-safe fallbacks) paired with a low rumbley rising cadence
           undertone across Stack 1 -> Stack 2 -> Stack 3 -> Unleash.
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

-- Missile Barrage proc alert, with Classic-safe passive proc fallbacks.
local MISSILE_BARRAGE_IDS = {
  568341, -- alert_ma_arcanemissles.ogg (Missile Barrage proc)
  568922, -- alert_dr_clearcasting.ogg
  569649, -- clearcasting_impact_chest.ogg (Classic fallback)
}

local function resolveProfile(echoKey, cfg)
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

local function playMissileBarrage(channel)
  if type(PlaySoundFile) == "function" then
    for i = 1, #MISSILE_BARRAGE_IDS do
      local ok, willPlay = pcall(PlaySoundFile, MISSILE_BARRAGE_IDS[i], channel)
      if ok and willPlay ~= false then
        return true
      end
    end
  end
  if type(PlaySound) == "function" and SOUNDKIT then
    local kit = SOUNDKIT.UI_POWER_AURA_GENERIC or SOUNDKIT.IG_SPELLBOOK_OPEN
    if kit then
      local ok = pcall(PlaySound, kit, channel)
      return ok
    end
  end
  return false
end

local function playRumbleCadence(cue, profile, channel)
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
  playMissileBarrage(channel)
  if soundCfg.mode ~= "blizzard" then
    playRumbleCadence(cue, profile, channel)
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
