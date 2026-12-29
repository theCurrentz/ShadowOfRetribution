--[[
  Purpose: ShadowUI-inspired dark options window (/sor) plus Blizzard Options -> AddOns
           launcher panel. Zero external AceGUI dependencies.
  Deps: ns.ECHO_ORDER, ns.ECHOES, ns.Overlay, ns.Audio, ns.StartPreview,
        ns.ResetDefaults, ns.RefreshNow, ns.Tracker.Probe
  Public: ns.Options.Init(db), ns.Options.Toggle(), ns.Options.Refresh()
]]

local addonName, ns = ...
ns = ns or {}

local Options = {}
ns.Options = Options

local CHANNELS = { "SFX", "Master", "Ambience", "Dialog" }
local FRAME_W = 456
local FRAME_H = 618

local win = nil
local refreshers = {}
local activeDB = nil

local function roundStep(v, step)
  return math.floor(v / step + 0.5) * step
end

local function makeDarkBox(frame, bgR, bgG, bgB, bgA, bdR, bdG, bdB, bdA)
  local bg = frame:CreateTexture(nil, "BACKGROUND")
  bg:SetAllPoints(frame)
  bg:SetColorTexture(bgR, bgG, bgB, bgA)

  local top = frame:CreateTexture(nil, "BORDER")
  top:SetHeight(1)
  top:SetPoint("TOPLEFT", frame, "TOPLEFT", 0, 0)
  top:SetPoint("TOPRIGHT", frame, "TOPRIGHT", 0, 0)
  top:SetColorTexture(bdR, bdG, bdB, bdA)

  local bot = frame:CreateTexture(nil, "BORDER")
  bot:SetHeight(1)
  bot:SetPoint("BOTTOMLEFT", frame, "BOTTOMLEFT", 0, 0)
  bot:SetPoint("BOTTOMRIGHT", frame, "BOTTOMRIGHT", 0, 0)
  bot:SetColorTexture(bdR, bdG, bdB, bdA)

  local left = frame:CreateTexture(nil, "BORDER")
  left:SetWidth(1)
  left:SetPoint("TOPLEFT", frame, "TOPLEFT", 0, 0)
  left:SetPoint("BOTTOMLEFT", frame, "BOTTOMLEFT", 0, 0)
  left:SetColorTexture(bdR, bdG, bdB, bdA)

  local right = frame:CreateTexture(nil, "BORDER")
  right:SetWidth(1)
  right:SetPoint("TOPRIGHT", frame, "TOPRIGHT", 0, 0)
  right:SetPoint("BOTTOMRIGHT", frame, "BOTTOMRIGHT", 0, 0)
  right:SetColorTexture(bdR, bdG, bdB, bdA)
end

local function makeButton(parent, label, w, h, onClick)
  local btn = CreateFrame("Button", nil, parent)
  btn:SetSize(w, h)
  makeDarkBox(btn, 0.11, 0.10, 0.12, 0.96, 0.44, 0.36, 0.22, 0.85)
  local hl = btn:CreateTexture(nil, "HIGHLIGHT")
  hl:SetAllPoints(btn)
  hl:SetColorTexture(1.0, 0.82, 0.34, 0.18)
  local text = btn:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  text:SetPoint("CENTER", btn, "CENTER", 0, 0)
  text:SetText(label)
  btn.label = text
  btn:SetScript("OnClick", onClick)
  return btn
end

local function makeSection(parent, text, y)
  local fs = parent:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  fs:SetPoint("TOPLEFT", parent, "TOPLEFT", 18, y)
  fs:SetTextColor(1.0, 0.80, 0.32, 1)
  fs:SetText(text)
  local line = parent:CreateTexture(nil, "ARTWORK")
  line:SetHeight(1)
  line:SetPoint("TOPLEFT", parent, "TOPLEFT", 18, y - 16)
  line:SetPoint("TOPRIGHT", parent, "TOPRIGHT", -18, y - 16)
  line:SetColorTexture(0.85, 0.66, 0.28, 0.32)
  return y - 24
end

local function makeCheck(parent, label, x, y, getter, setter)
  local cb = CreateFrame("CheckButton", nil, parent, "UICheckButtonTemplate")
  cb:SetSize(22, 22)
  cb:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y)
  local text = parent:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  text:SetPoint("LEFT", cb, "RIGHT", 2, 0)
  text:SetText(label)
  cb:SetScript("OnClick", function(self)
    setter(self:GetChecked() == true)
    if ns.RefreshNow then
      ns.RefreshNow()
    end
  end)
  refreshers[#refreshers + 1] = function()
    cb:SetChecked(getter() == true)
  end
  return cb
end

local function makeSlider(parent, label, x, y, width, minV, maxV, step, fmt, getter, setter)
  local title = parent:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  title:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y)
  title:SetText(label)

  local valText = parent:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  valText:SetPoint("TOPRIGHT", parent, "TOPLEFT", x + width, y)
  valText:SetTextColor(1.0, 0.84, 0.38, 1)

  local sl = CreateFrame("Slider", nil, parent, "OptionsSliderTemplate")
  sl:SetSize(width, 16)
  sl:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y - 14)
  sl:SetMinMaxValues(minV, maxV)
  sl:SetValueStep(step)
  if sl.SetObeyStepOnDrag then
    sl:SetObeyStepOnDrag(true)
  end
  if sl.Low then sl.Low:SetText("") end
  if sl.High then sl.High:SetText("") end
  if sl.Text then sl.Text:SetText("") end

  local updating = false
  sl:SetScript("OnValueChanged", function(_, raw)
    if updating then return end
    local v = roundStep(raw, step)
    valText:SetText(string.format(fmt, v))
    setter(v)
    if ns.Overlay and ns.Overlay.ApplyLayout then
      ns.Overlay.ApplyLayout(activeDB)
    end
  end)

  refreshers[#refreshers + 1] = function()
    updating = true
    local v = getter()
    sl:SetValue(v)
    valText:SetText(string.format(fmt, v))
    updating = false
  end
  return sl
end

local function cycleChannel(cur)
  for i = 1, #CHANNELS do
    if CHANNELS[i] == cur then
      return CHANNELS[(i % #CHANNELS) + 1]
    end
  end
  return CHANNELS[1]
end

local function buildWindow(db)
  activeDB = db
  local f = CreateFrame("Frame", "ShadowOfRetributionOptionsFrame", UIParent)
  f:SetSize(FRAME_W, FRAME_H)
  f:SetPoint("CENTER", UIParent, "CENTER", 0, 20)
  f:SetFrameStrata("DIALOG")
  f:SetClampedToScreen(true)
  f:SetMovable(true)
  f:EnableMouse(true)
  f:RegisterForDrag("LeftButton")
  f:SetScript("OnDragStart", f.StartMoving)
  f:SetScript("OnDragStop", f.StopMovingOrSizing)
  f:Hide()

  if UISpecialFrames then
    table.insert(UISpecialFrames, "ShadowOfRetributionOptionsFrame")
  end

  makeDarkBox(f, 0.05, 0.05, 0.06, 0.94, 0.48, 0.38, 0.22, 0.92)

  -- Title bar
  local title = f:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  title:SetPoint("TOPLEFT", f, "TOPLEFT", 18, -14)
  title:SetTextColor(1.0, 0.84, 0.34, 1)
  title:SetText("Shadow of Retribution")

  local sub = f:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  sub:SetPoint("LEFT", title, "RIGHT", 10, -1)
  sub:SetText("Unsealed Wrath Overlay")

  local closeBtn = makeButton(f, "X", 24, 22, function() f:Hide() end)
  closeBtn:SetPoint("TOPRIGHT", f, "TOPRIGHT", -12, -12)

  -- Top quick-action strip
  local y = -46
  local btnTest = makeButton(f, "Preview (Test)", 106, 24, function() ns.StartPreview() end)
  btnTest:SetPoint("TOPLEFT", f, "TOPLEFT", 18, y)
  local btnLock = makeButton(f, "Unlock / Move", 104, 24, function()
    local u = ns.Overlay.ToggleUnlock(activeDB)
    btnLock.label:SetText(u and "Lock Overlay" or "Unlock / Move")
  end)
  btnLock:SetPoint("LEFT", btnTest, "RIGHT", 6, 0)
  refreshers[#refreshers + 1] = function()
    btnLock.label:SetText(ns.Overlay.IsUnlocked() and "Lock Overlay" or "Unlock / Move")
  end
  local btnProbe = makeButton(f, "Probe Auras", 96, 24, function()
    ns.Tracker.Probe(activeDB, ns.Print)
  end)
  btnProbe:SetPoint("LEFT", btnLock, "RIGHT", 6, 0)
  local btnReset = makeButton(f, "Reset", 72, 24, function() ns.ResetDefaults() end)
  btnReset:SetPoint("LEFT", btnProbe, "RIGHT", 6, 0)

  -- General & Visuals
  y = makeSection(f, "Overlay & Visuals", y - 38)
  makeCheck(f, "Enable Overlay", 18, y,
    function() return activeDB.enabled end,
    function(v) activeDB.enabled = v end)
  makeCheck(f, "Paladin Only", 164, y,
    function() return activeDB.paladinOnly end,
    function(v) activeDB.paladinOnly = v end)
  makeCheck(f, "Show Out of Combat", 292, y,
    function() return activeDB.showOutsideCombat end,
    function(v) activeDB.showOutsideCombat = v end)

  y = y - 24
  makeCheck(f, "Holy Power Pips", 18, y,
    function() return activeDB.showPips end,
    function(v) activeDB.showPips = v end)
  makeCheck(f, "Swap / Unleash Pulse", 164, y,
    function() return activeDB.showSwapCue end,
    function(v) activeDB.showSwapCue = v end)
  makeCheck(f, "Unleash Burst", 322, y,
    function() return activeDB.showUnleashBurst end,
    function(v) activeDB.showUnleashBurst = v end)

  y = y - 24
  makeCheck(f, "Countdown Text", 18, y,
    function() return activeDB.showTimer end,
    function(v) activeDB.showTimer = v end)
  makeCheck(f, "Swap-Back Cue", 164, y,
    function() return activeDB.showSwapBackCue end,
    function(v) activeDB.showSwapBackCue = v end)
  makeCheck(f, "Missing Seal Alert", 302, y,
    function() return activeDB.showMissingSeal end,
    function(v) activeDB.showMissingSeal = v end)

  y = y - 24
  makeCheck(f, "Crusader Applied -> Swap Seal Reminder (Ret & Prot)", 18, y,
    function() return activeDB.showCrusaderSwap end,
    function(v) activeDB.showCrusaderSwap = v end)

  y = y - 30
  makeSlider(f, "Scale", 18, y, 198, 0.50, 1.80, 0.05, "%.2f",
    function() return activeDB.scale end,
    function(v) activeDB.scale = v end)
  makeSlider(f, "Spacing from Center", 236, y, 200, 60, 420, 5, "%d px",
    function() return activeDB.spacing end,
    function(v) activeDB.spacing = v end)

  y = y - 38
  makeSlider(f, "Vertical Offset", 18, y, 198, -260, 260, 2, "%d px",
    function() return activeDB.offsetY end,
    function(v) activeDB.offsetY = v end)
  makeSlider(f, "Opacity", 236, y, 200, 10, 100, 5, "%d%%",
    function() return math.floor((activeDB.alpha or 0.95) * 100 + 0.5) end,
    function(v) activeDB.alpha = v / 100 end)

  y = y - 38
  makeSlider(f, "Glow Intensity", 18, y, 198, 0.30, 1.80, 0.05, "%.2f",
    function() return activeDB.glowIntensity end,
    function(v) activeDB.glowIntensity = v end)
  makeSlider(f, "Particle Density", 236, y, 200, 0.00, 2.00, 0.10, "%.1f",
    function() return activeDB.particleDensity end,
    function(v) activeDB.particleDensity = v end)

  -- Audio section
  y = makeSection(f, "Proc Sound (Missile Barrage + Low Rumble)", y - 42)
  makeCheck(f, "Enable Sound", 18, y,
    function() return activeDB.sound.enabled end,
    function(v) activeDB.sound.enabled = v end)
  makeCheck(f, "Low Rumble Cadence", 142, y,
    function() return activeDB.sound.mode ~= "blizzard" end,
    function(v) activeDB.sound.mode = v and "custom" or "blizzard" end)

  local chBtn = makeButton(f, "SFX", 96, 22, function(self)
    activeDB.sound.channel = cycleChannel(activeDB.sound.channel)
    self.label:SetText("Channel: " .. activeDB.sound.channel)
  end)
  chBtn:SetPoint("TOPRIGHT", f, "TOPRIGHT", -18, y)

  refreshers[#refreshers + 1] = function()
    chBtn.label:SetText("Channel: " .. activeDB.sound.channel)
  end

  y = y - 28
  local soundCues = {
    { key = "stack1", cue = "stack_1", label = "Stack 1", x = 18 },
    { key = "stack2", cue = "stack_2", label = "Stack 2", x = 124 },
    { key = "stack3", cue = "stack_3", label = "Stack 3", x = 230 },
    { key = "unleash", cue = "unleash", label = "Unleash", x = 336 },
  }
  for i = 1, #soundCues do
    local entry = soundCues[i]
    makeCheck(f, entry.label, entry.x, y,
      function() return activeDB.sound[entry.key] end,
      function(v) activeDB.sound[entry.key] = v end)
    local play = makeButton(f, ">", 20, 18, function()
      local profile = (i % 2 == 0) and "righteousness" or "command"
      ns.Audio.Preview(entry.cue, profile, activeDB)
    end)
    play:SetPoint("TOPLEFT", f, "TOPLEFT", entry.x + 68, y - 2)
  end

  -- Side Mapping section
  y = makeSection(f, "Echo Side Mapping (click to flip side)", y - 34)
  local order = ns.ECHO_ORDER
  for i = 1, #order do
    local key = order[i]
    local meta = ns.ECHOES[key]
    local col = (i - 1) % 2
    local row = math.floor((i - 1) / 2)
    local bx = 18 + col * 214
    local by = y - row * 28

    local btn = makeButton(f, "", 206, 22, function()
      local cur = activeDB.sideMap[key] or meta.defaultSide
      activeDB.sideMap[key] = (cur == "left") and "right" or "left"
      Options.Refresh()
      if ns.RefreshNow then
        ns.RefreshNow()
      end
    end)
    btn:SetPoint("TOPLEFT", f, "TOPLEFT", bx, by)

    local swatch = btn:CreateTexture(nil, "OVERLAY")
    swatch:SetSize(10, 10)
    swatch:SetPoint("LEFT", btn, "LEFT", 8, 0)
    swatch:SetColorTexture(meta.color[1], meta.color[2], meta.color[3], 1)

    local nameText = btn:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    nameText:SetPoint("LEFT", swatch, "RIGHT", 6, 0)
    nameText:SetText(meta.name:gsub("^Echo of ", ""))

    local sideText = btn:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    sideText:SetPoint("RIGHT", btn, "RIGHT", -8, 0)

    refreshers[#refreshers + 1] = function()
      local side = activeDB.sideMap[key] or meta.defaultSide
      if side == "left" then
        sideText:SetText("LEFT")
        sideText:SetTextColor(1.0, 0.78, 0.24, 1)
      else
        sideText:SetText("RIGHT")
        sideText:SetTextColor(0.62, 0.86, 1.0, 1)
      end
    end
  end

  -- Footer hint
  local foot = f:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  foot:SetPoint("BOTTOM", f, "BOTTOM", 0, 14)
  foot:SetText("/sor  |  /sor test  |  /sor lock  |  /sor opacity <10-100>  |  /sor probe  |  /sor reset")

  return f
end

local function registerBlizzardCategory()
  if not Settings or type(Settings.RegisterCanvasLayoutCategory) ~= "function" then
    return
  end
  local panel = CreateFrame("Frame", "ShadowOfRetributionBlizzPanel", UIParent)
  panel.name = ns.DISPLAY_NAME
  panel:Hide()

  local title = panel:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  title:SetPoint("TOPLEFT", panel, "TOPLEFT", 16, -16)
  title:SetText(ns.DISPLAY_NAME)

  local desc = panel:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  desc:SetPoint("TOPLEFT", title, "BOTTOMLEFT", 0, -8)
  desc:SetText("Spell Activation Overlay-style Paladin Unsealed Wrath & Seal tracker.")

  local openBtn = CreateFrame("Button", nil, panel, "UIPanelButtonTemplate")
  openBtn:SetSize(200, 28)
  openBtn:SetPoint("TOPLEFT", desc, "BOTTOMLEFT", 0, -16)
  openBtn:SetText("Open Configuration Window")
  openBtn:SetScript("OnClick", function()
    Options.Toggle()
  end)

  local ok, category = pcall(Settings.RegisterCanvasLayoutCategory, panel, panel.name)
  if ok and category then
    pcall(Settings.RegisterAddOnCategory, category)
  end
end

function Options.Init(db)
  activeDB = db
  if not win then
    win = buildWindow(db)
    registerBlizzardCategory()
  end
  Options.Refresh()
end

function Options.Refresh()
  if not win or not activeDB then
    return
  end
  for i = 1, #refreshers do
    refreshers[i]()
  end
end

function Options.Toggle()
  if not win then
    win = buildWindow(ns.GetDB())
  end
  activeDB = ns.GetDB()
  if win:IsShown() then
    win:Hide()
  else
    Options.Refresh()
    win:Show()
  end
end
