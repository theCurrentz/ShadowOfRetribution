--[[
  Purpose: Addon bootstrap, SavedVariables lifecycle, event wiring, slash commands,
           and scripted /sor test preview sequence.
  Deps: ns.DEFAULTS, ns.CopyDefaults, ns.Logic, ns.Tracker, ns.Audio,
        ns.Overlay, ns.Options
  Public: ns.Print(msg), ns.GetDB(), ns.HandleSlash(input), ns.StartPreview(),
          ns.StopPreview(), ns.RefreshNow()
]]

local addonName, ns = ...
ns = ns or {}

local eventFrame = CreateFrame("Frame", "ShadowOfRetributionEventFrame")
local state = ns.Logic.NewState()
local db = nil
local isPaladin = false
local previewTimer = nil
local previewStep = 0
local inCombat = false
local crusaderJudged = false

function ns.Print(msg)
  local prefix = "|cffffc94dShadow of Retribution:|r "
  if DEFAULT_CHAT_FRAME and DEFAULT_CHAT_FRAME.AddMessage then
    DEFAULT_CHAT_FRAME:AddMessage(prefix .. tostring(msg))
  else
    print(prefix .. tostring(msg))
  end
end

function ns.GetDB()
  if not db then
    db = ns.CopyDefaults({}, ns.DEFAULTS)
  end
  return db
end

function ns.IsPaladin()
  return isPaladin
end

function ns.ShouldRunLive()
  local cfg = ns.GetDB()
  if not cfg.enabled then
    return false
  end
  if cfg.paladinOnly and not isPaladin then
    return false
  end
  if not cfg.showOutsideCombat and not inCombat then
    return false
  end
  return true
end

local function handleEvents(events, cfg)
  for i = 1, #events do
    local ev = events[i]
    if ev.type == "stack_gain" then
      if ns.Audio then
        ns.Audio.PlayStack(ev.stacks, ev.echoKey, cfg)
      end
      if ns.Overlay then
        ns.Overlay.OnStackGain(ev.side, ev.echoKey, ev.stacks, ev.isMax, cfg)
      end
    elseif ev.type == "unleash" then
      if ns.Audio then
        ns.Audio.PlayUnleash(ev.echoKey, ev.wasMax, cfg)
      end
      if ns.Overlay and cfg.showUnleashBurst then
        ns.Overlay.OnUnleash(ev.side, ev.echoKey, ev.wasMax, cfg)
      end
    end
  end
end

function ns.RefreshNow()
  if previewTimer then
    return
  end
  local cfg = ns.GetDB()
  if not ns.ShouldRunLive() then
    if ns.Overlay and not ns.Overlay.IsUnlocked() then
      ns.Overlay.Update(nil, nil, cfg)
    end
    return
  end
  local snapshot = ns.Tracker.ReadSnapshot(cfg)
  if not snapshot.secret and not snapshot.sealSecret and snapshot.activeSealKey ~= "crusader" then
    crusaderJudged = false
  end
  snapshot.inCombat = inCombat
  snapshot.crusaderJudged = crusaderJudged
  local now = (type(GetTime) == "function") and GetTime() or 0
  local leftSlot, rightSlot, events, status = ns.Logic.Step(state, snapshot, cfg.sideMap, now)
  handleEvents(events, cfg)
  if ns.Overlay then
    ns.Overlay.Update(leftSlot, rightSlot, cfg, status)
  end
end

function ns.StopPreview()
  if previewTimer then
    previewTimer:SetScript("OnUpdate", nil)
    previewTimer = nil
  end
  previewStep = 0
  state = ns.Logic.NewState()
  if ns.Overlay then
    ns.Overlay.Update(nil, nil, ns.GetDB())
  end
  ns.RefreshNow()
end

-- Scripted showcase: sweeps both arcs 0 -> 1 -> 2 -> 3 (swap cue) -> 3 (unleash cue) -> unleash burst!
function ns.StartPreview()
  if previewTimer then
    ns.StopPreview()
    return
  end

  local cfg = ns.GetDB()
  local previewState = ns.Logic.NewState()
  local now = (type(GetTime) == "function") and GetTime() or 100
  local steps = {
    { t = 0.0, label = "In combat without a Seal — NO SEAL alert", left = 0, right = 0, seal = nil, combat = true },
    { t = 1.1, label = "Judged Seal of the Crusader — SWAP SEAL cue!", left = 0, right = 0, seal = "crusader", crusaderJudged = true, combat = true },
    { t = 2.3, label = "Swapped to Command + Stack 1", left = 1, right = 0, seal = "command", combat = true },
    { t = 3.1, label = "Stack 2 (Command)", left = 2, right = 0, seal = "command", combat = true },
    { t = 3.9, label = "Stack 3 — SWAP SEAL!", left = 3, right = 0, seal = "command", combat = true },
    { t = 5.0, label = "Swapped to Righteousness — UNLEASH!", left = 3, right = 0, seal = "righteousness", combat = true },
    { t = 5.8, label = "Command UNLEASHED! + Right 1 (<< Command swap-back cue)", left = 0, right = 1, seal = "righteousness", combat = true },
    { t = 7.0, label = "Swapped back to Command (cue cleared)", left = 0, right = 1, seal = "command", combat = true },
    { t = 7.9, label = "Both sides blazing!", left = 3, right = 3, seal = "command", combat = true },
    { t = 9.1, label = "Full unleash!", left = 0, right = 0, seal = "command", combat = false },
    { t = 10.0, label = "Done", stop = true },
  }

  local elapsed = 0
  previewStep = 0
  ns.Print("Playing preview sequence... (run /sor test again to stop)")

  local driver = CreateFrame("Frame", nil, UIParent)
  previewTimer = driver
  driver:SetScript("OnUpdate", function(_, dt)
    elapsed = elapsed + dt
    local nextIdx = previewStep + 1
    local entry = steps[nextIdx]
    while entry and elapsed >= entry.t do
      previewStep = nextIdx
      if entry.stop then
        ns.StopPreview()
        return
      end
      local curNow = (type(GetTime) == "function") and GetTime() or (now + elapsed)
      local echoes = {}
      if entry.left > 0 then
        echoes.command = { stacks = entry.left, duration = 15, expirationTime = curNow + 15 }
      end
      if entry.right > 0 then
        echoes.righteousness = { stacks = entry.right, duration = 15, expirationTime = curNow + 15 }
      end
      local leftSlot, rightSlot, events, status = ns.Logic.Step(previewState, {
        secret = false,
        inCombat = entry.combat == true,
        crusaderJudged = entry.crusaderJudged == true,
        activeSealKey = entry.seal,
        echoes = echoes,
      }, cfg.sideMap, curNow)
      handleEvents(events, cfg)
      if ns.Overlay then
        ns.Overlay.Update(leftSlot, rightSlot, cfg, status)
      end
      nextIdx = previewStep + 1
      entry = steps[nextIdx]
    end
  end)
end

function ns.ResetDefaults()
  ShadowOfRetributionDB = ns.CopyDefaults({}, ns.DEFAULTS)
  db = ShadowOfRetributionDB
  if ns.Overlay then
    ns.Overlay.ApplyLayout(db)
  end
  if ns.Options and ns.Options.Refresh then
    ns.Options.Refresh()
  end
  ns.RefreshNow()
  ns.Print("Settings reset to defaults.")
end

function ns.HandleSlash(input)
  input = (input or ""):match("^%s*(.-)%s*$") or ""
  local cmd, rest = input:match("^(%S+)%s*(.*)$")
  cmd = (cmd or ""):lower()

  if cmd == "" or cmd == "config" or cmd == "options" or cmd == "opt" then
    if ns.Options and ns.Options.Toggle then
      ns.Options.Toggle()
    end
  elseif cmd == "opacity" or cmd == "alpha" then
    local val = tonumber(rest)
    if val then
      if val > 1 then
        val = val / 100
      end
      if val < 0.10 then val = 0.10 end
      if val > 1.00 then val = 1.00 end
      val = math.floor(val * 20 + 0.5) / 20
      local cfg = ns.GetDB()
      cfg.alpha = val
      if ns.Overlay and ns.Overlay.ApplyLayout then
        ns.Overlay.ApplyLayout(cfg)
      end
      if ns.Options and ns.Options.Refresh then
        ns.Options.Refresh()
      end
      ns.Print(string.format("Opacity set to %d%%.", math.floor(val * 100 + 0.5)))
    else
      ns.Print(string.format("Opacity is %d%%. Usage: /sor opacity <10-100>", math.floor((ns.GetDB().alpha or 0.95) * 100 + 0.5)))
    end
  elseif cmd == "test" or cmd == "preview" or cmd == "demo" then
    ns.StartPreview()
  elseif cmd == "lock" or cmd == "unlock" or cmd == "move" then
    if ns.Overlay and ns.Overlay.ToggleUnlock then
      local unlocked = ns.Overlay.ToggleUnlock(ns.GetDB())
      if ns.Options and ns.Options.Refresh then
        ns.Options.Refresh()
      end
      ns.Print(unlocked and "Overlay UNLOCKED — drag either arc to reposition, /sor lock to save." or "Overlay LOCKED.")
    end
  elseif cmd == "probe" or cmd == "debug" then
    ns.Tracker.Probe(ns.GetDB(), ns.Print)
  elseif cmd == "mute" or cmd == "sound" then
    local cfg = ns.GetDB()
    cfg.sound.enabled = not cfg.sound.enabled
    if ns.Options and ns.Options.Refresh then
      ns.Options.Refresh()
    end
    ns.Print("Sound " .. (cfg.sound.enabled and "enabled." or "muted."))
  elseif cmd == "reset" then
    ns.ResetDefaults()
  else
    ns.Print("Commands: /sor (options), /sor test, /sor lock, /sor opacity <10-100>, /sor probe, /sor mute, /sor reset")
  end
end

local function onEvent(_, event, arg1, _, arg3)
  if event == "ADDON_LOADED" then
    if arg1 ~= ns.ADDON_NAME then
      return
    end
    ShadowOfRetributionDB = ns.CopyDefaults(ShadowOfRetributionDB, ns.DEFAULTS)
    db = ShadowOfRetributionDB
    local _, classFile = UnitClass("player")
    isPaladin = (classFile == "PALADIN")
    inCombat = (type(InCombatLockdown) == "function") and (InCombatLockdown() == true) or false

    ns.Tracker.RequestSpellMetadata()
    if ns.Overlay and ns.Overlay.Init then
      ns.Overlay.Init(db)
    end
    if ns.Options and ns.Options.Init then
      ns.Options.Init(db)
    end

    SLASH_SHADOWOFRETRIBUTION1 = "/sor"
    SLASH_SHADOWOFRETRIBUTION2 = "/shadowofret"
    SlashCmdList["SHADOWOFRETRIBUTION"] = ns.HandleSlash

    eventFrame:UnregisterEvent("ADDON_LOADED")
  elseif event == "PLAYER_ENTERING_WORLD" then
    inCombat = (type(InCombatLockdown) == "function") and (InCombatLockdown() == true) or false
    ns.RefreshNow()
  elseif event == "UNIT_AURA" or event == "PLAYER_TARGET_CHANGED" then
    ns.RefreshNow()
  elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
    local isSecretUnit = (type(issecretvalue) == "function") and issecretvalue(arg1)
    if isSecretUnit or (arg1 ~= nil and arg1 ~= "player") then
      return
    end
    if ns.Tracker.IsCrusaderSealSpell(arg3) then
      crusaderJudged = false
      ns.RefreshNow()
    elseif ns.Tracker.IsJudgementSpell(arg3) then
      if state.activeSealKey == "crusader" or ns.Tracker.IsCrusaderActive(ns.GetDB()) then
        crusaderJudged = true
        ns.RefreshNow()
      end
    end
  elseif event == "PLAYER_REGEN_DISABLED" then
    inCombat = true
    ns.RefreshNow()
  elseif event == "PLAYER_REGEN_ENABLED" then
    inCombat = false
    crusaderJudged = false
    ns.RefreshNow()
  end
end

eventFrame:RegisterEvent("ADDON_LOADED")
eventFrame:RegisterEvent("PLAYER_ENTERING_WORLD")
eventFrame:RegisterEvent("PLAYER_REGEN_DISABLED")
eventFrame:RegisterEvent("PLAYER_REGEN_ENABLED")
eventFrame:RegisterEvent("PLAYER_TARGET_CHANGED")
if type(eventFrame.RegisterUnitEvent) == "function" then
  eventFrame:RegisterUnitEvent("UNIT_AURA", "player")
  eventFrame:RegisterUnitEvent("UNIT_SPELLCAST_SUCCEEDED", "player")
else
  eventFrame:RegisterEvent("UNIT_AURA")
  eventFrame:RegisterEvent("UNIT_SPELLCAST_SUCCEEDED")
end
eventFrame:SetScript("OnEvent", onEvent)
