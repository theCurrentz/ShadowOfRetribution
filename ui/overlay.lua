--[[
  Purpose: Spell Activation Overlay-inspired left/right holy crescent arcs with
           multi-layer additive animation, Holy Power diamond pips, unleash bursts,
           swap-seal pulse cue, optional countdown text, and symmetric drag unlock.
  Deps: ns.MEDIA_PATH, ns.ECHOES, ns.Particles
  Public: ns.Overlay.Init(db), ns.Overlay.ApplyLayout(db),
          ns.Overlay.Update(leftSlot, rightSlot, db),
          ns.Overlay.OnStackGain(side, echoKey, stacks, isMax, db),
          ns.Overlay.OnUnleash(side, echoKey, wasMax, db),
          ns.Overlay.ToggleUnlock(db), ns.Overlay.IsUnlocked()
]]

local addonName, ns = ...
ns = ns or {}

local Overlay = {}
ns.Overlay = Overlay

local ARC_W = 190
local ARC_H = 380
local PIP_SIZE = 28
local MAX_STACKS = ns.MAX_STACKS or 3
local TWO_PI = math.pi * 2

local rootFrame = nil
local guideFrame = nil
local missingWidget = nil
local missingSealFlag = false
local crusaderSwapFlag = false
local missingDisplayAlpha = 0
local sides = {}
local unlocked = false
local animating = false
local animClock = 0
local currentDB = nil

local function clamp(v, lo, hi)
  if v < lo then return lo end
  if v > hi then return hi end
  return v
end

local function setMirroredTexCoord(tex, side)
  if side == "right" then
    tex:SetTexCoord(1, 0, 0, 1)
  else
    tex:SetTexCoord(0, 1, 0, 1)
  end
end

local function echoMeta(key)
  return (key and ns.ECHOES and ns.ECHOES[key]) or ns.ECHOES.command
end

-- Place 3 diamond Holy Power pips along the inner curve of each arc (bottom -> middle -> top).
local function pipAnchorOffset(side, index)
  local alongValues = { 0.44, 0.0, -0.44 }
  local along = alongValues[index] or 0
  local maxTheta = 0.86
  local theta = along * maxTheta
  local targetR = 1.01 - 0.06 * (along * along)
  local xNorm = 1.38 - (targetR * math.cos(theta)) / 1.48
  local yNorm = 0.5 - (targetR * math.sin(theta)) / 2.18
  local px = (xNorm - 0.5) * ARC_W + 14
  local py = (yNorm - 0.5) * ARC_H
  if side == "right" then
    px = -px
  end
  return px, py
end

local function createSideFrame(side)
  local frame = CreateFrame("Frame", "ShadowOfRetribution_" .. side, rootFrame)
  frame:SetSize(ARC_W, ARC_H)
  frame:SetFrameStrata("MEDIUM")
  frame:SetClampedToScreen(true)
  frame:EnableMouse(false)
  frame:SetMovable(true)

  -- 3 progressive crescent segments (1=bottom, 2=middle, 3=top) for 3-stack cadence
  local segs = {}
  for i = 1, MAX_STACKS do
    local seg = frame:CreateTexture(nil, "ARTWORK")
    seg:SetAllPoints(frame)
    seg:SetTexture(ns.MEDIA_PATH .. "arc_seg" .. i .. ".tga")
    seg:SetBlendMode("ADD")
    setMirroredTexCoord(seg, side)
    seg:SetAlpha(0)
    segs[i] = seg
  end

  local flare = frame:CreateTexture(nil, "BACKGROUND")
  flare:SetAllPoints(frame)
  flare:SetTexture(ns.MEDIA_PATH .. "arc_flare.tga")
  flare:SetBlendMode("ADD")
  setMirroredTexCoord(flare, side)
  flare:SetAlpha(0)

  local base = frame:CreateTexture(nil, "ARTWORK")
  base:SetAllPoints(frame)
  base:SetTexture(ns.MEDIA_PATH .. "arc_base.tga")
  base:SetBlendMode("ADD")
  setMirroredTexCoord(base, side)
  base:SetAlpha(0)

  local runes = frame:CreateTexture(nil, "OVERLAY")
  runes:SetAllPoints(frame)
  runes:SetTexture(ns.MEDIA_PATH .. "arc_runes.tga")
  runes:SetBlendMode("ADD")
  setMirroredTexCoord(runes, side)
  runes:SetAlpha(0)

  local halo = frame:CreateTexture(nil, "OVERLAY")
  halo:SetTexture(ns.MEDIA_PATH .. "halo_burst.tga")
  halo:SetBlendMode("ADD")
  halo:SetSize(160, 160)
  local hx = (side == "right") and -26 or 26
  halo:SetPoint("CENTER", frame, "CENTER", hx, 0)
  halo:SetAlpha(0)
  halo:Hide()

  -- Holy Power diamond pips (background socket + lit crystal)
  local pips = {}
  local pipBgs = {}
  for i = 1, MAX_STACKS do
    local px, py = pipAnchorOffset(side, i)
    local bg = frame:CreateTexture(nil, "BORDER")
    bg:SetTexture(ns.MEDIA_PATH .. "pip_diamond_bg.tga")
    bg:SetSize(PIP_SIZE, PIP_SIZE)
    bg:SetPoint("CENTER", frame, "CENTER", px, py)
    bg:SetAlpha(0)
    pipBgs[i] = bg

    local gem = frame:CreateTexture(nil, "OVERLAY")
    gem:SetTexture(ns.MEDIA_PATH .. "pip_diamond.tga")
    gem:SetBlendMode("ADD")
    gem:SetSize(PIP_SIZE, PIP_SIZE)
    gem:SetPoint("CENTER", frame, "CENTER", px, py)
    gem:SetAlpha(0)
    pips[i] = gem
  end

  local timerText = frame:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  local tx = (side == "right") and -58 or 58
  timerText:SetPoint("CENTER", frame, "CENTER", tx, 0)
  timerText:SetFont(timerText:GetFont(), 16, "OUTLINE")
  timerText:SetText("")
  timerText:Hide()

  local swapBackText = frame:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  swapBackText:SetFont(swapBackText:GetFont(), 13, "OUTLINE")
  if side == "right" then
    swapBackText:SetPoint("RIGHT", pips[1], "LEFT", -8, 0)
  else
    swapBackText:SetPoint("LEFT", pips[1], "RIGHT", 8, 0)
  end
  swapBackText:SetText("")
  swapBackText:Hide()

  -- Unlock-mode drag visual
  local dragBox = frame:CreateTexture(nil, "BACKGROUND", nil, -1)
  dragBox:SetAllPoints(frame)
  dragBox:SetColorTexture(1, 0.82, 0.25, 0.14)
  dragBox:Hide()

  local dragLabel = frame:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  dragLabel:SetPoint("TOP", frame, "TOP", 0, 16)
  dragLabel:SetText(side == "left" and "Command (Left)" or "Righteousness (Right)")
  dragLabel:Hide()

  -- Symmetric drag support when unlocked
  frame:RegisterForDrag("LeftButton")
  frame:SetScript("OnDragStart", function(self)
    if not unlocked then return end
    self:StartMoving()
  end)
  frame:SetScript("OnDragStop", function(self)
    if not unlocked then return end
    self:StopMovingOrSizing()
    if not currentDB then return end
    local cx, cy = UIParent:GetCenter()
    local fx, fy = self:GetCenter()
    if cx and cy and fx and fy then
      local scale = currentDB.scale or 1
      local dx = math.abs(fx - cx) / scale
      local dy = (fy - cy) / scale
      currentDB.spacing = clamp(math.floor(dx + 0.5), 60, 520)
      currentDB.offsetY = clamp(math.floor(dy + 0.5), -320, 320)
      Overlay.ApplyLayout(currentDB)
      if ns.Options and ns.Options.Refresh then
        ns.Options.Refresh()
      end
    end
  end)

  local pool = ns.Particles.CreatePool(frame, side, ARC_W, ARC_H)

  return {
    side = side,
    frame = frame,
    segs = segs,
    flare = flare,
    base = base,
    runes = runes,
    halo = halo,
    pips = pips,
    pipBgs = pipBgs,
    timerText = timerText,
    swapBackText = swapBackText,
    lastSwapBackKey = nil,
    lastSwapBackDir = nil,
    dragBox = dragBox,
    dragLabel = dragLabel,
    particles = pool,
    -- Animation state
    slot = nil,
    lastEchoKey = (side == "left") and "command" or "righteousness",
    displayAlpha = 0,
    targetAlpha = 0,
    gainFlash = 0,
    pipPop = { 0, 0, 0 },
    segPop = { 0, 0, 0 },
    unleashAge = -1,
    unleashDur = 0.52,
    unleashWasMax = false,
    unleashColor = { 1, 0.8, 0.25 },
  }
end

local function createMissingWidget()
  local f = CreateFrame("Frame", "ShadowOfRetribution_MissingSeal", rootFrame)
  f:SetSize(160, 56)
  f:SetFrameStrata("MEDIUM")
  f:EnableMouse(false)

  local halo = f:CreateTexture(nil, "BACKGROUND")
  halo:SetTexture(ns.MEDIA_PATH .. "halo_burst.tga")
  halo:SetBlendMode("ADD")
  halo:SetSize(76, 76)
  halo:SetPoint("CENTER", f, "CENTER", 0, 8)
  halo:SetVertexColor(1.00, 0.32, 0.14)
  halo:SetAlpha(0)

  local socket = f:CreateTexture(nil, "BORDER")
  socket:SetTexture(ns.MEDIA_PATH .. "pip_diamond_bg.tga")
  socket:SetSize(30, 30)
  socket:SetPoint("CENTER", f, "CENTER", 0, 8)
  socket:SetVertexColor(1.00, 0.56, 0.30)
  socket:SetAlpha(0)

  local gem = f:CreateTexture(nil, "OVERLAY")
  gem:SetTexture(ns.MEDIA_PATH .. "pip_diamond.tga")
  gem:SetBlendMode("ADD")
  gem:SetSize(22, 22)
  gem:SetPoint("CENTER", f, "CENTER", 0, 8)
  gem:SetVertexColor(1.00, 0.30, 0.14)
  gem:SetAlpha(0)

  local label = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  label:SetFont(label:GetFont(), 13, "OUTLINE")
  label:SetPoint("TOP", socket, "BOTTOM", 0, -2)
  label:SetTextColor(1.00, 0.78, 0.36)
  label:SetText("NO SEAL")
  label:SetAlpha(0)

  local subLabel = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  subLabel:SetFont(subLabel:GetFont(), 10, "OUTLINE")
  subLabel:SetPoint("TOP", label, "BOTTOM", 0, -1)
  subLabel:SetTextColor(1.00, 0.72, 0.58)
  subLabel:SetText("")
  subLabel:SetAlpha(0)

  f:Hide()
  return {
    frame = f,
    halo = halo,
    socket = socket,
    gem = gem,
    label = label,
    subLabel = subLabel,
    mode = "missing",
  }
end

local function ensureDriverActive()
  if not rootFrame or animating then
    return
  end
  animating = true
  rootFrame:SetScript("OnUpdate", function(_, rawDt)
    local dt = rawDt
    if dt > 0.05 then
      dt = 0.05
    end
    animClock = animClock + dt
    Overlay._Tick(dt)
  end)
end

local function stopDriverIfIdle()
  if not animating or unlocked then
    return
  end
  if missingSealFlag or crusaderSwapFlag or missingDisplayAlpha > 0.008 then
    return
  end
  for _, name in ipairs({ "left", "right" }) do
    local s = sides[name]
    if s then
      if s.slot and s.slot.stacks > 0 then
        return
      end
      if s.displayAlpha > 0.008 then
        return
      end
      if s.unleashAge >= 0 then
        return
      end
      if s.particles and s.particles:HasActive() then
        return
      end
    end
  end
  animating = false
  rootFrame:SetScript("OnUpdate", nil)
end

local function updateSideVisual(s, dt, cfg)
  local slot = s.slot
  local meta = echoMeta(slot and slot.key or s.lastEchoKey)
  local baseCol = meta.color
  local coreCol = meta.coreColor
  local accentCol = meta.accentColor
  local pipCol = meta.pipColor

  local stacks = slot and slot.stacks or 0
  local isMax = slot and slot.isMax or false
  local swapState = slot and slot.swapState or "none"
  local glowMult = cfg.glowIntensity or 1.0
  local density = cfg.particleDensity or 1.0
  local globalAlpha = cfg.alpha or 0.95

  -- Target overall visibility
  if unlocked then
    s.targetAlpha = math.max(stacks > 0 and 1 or 0, 0.55)
  elseif stacks <= 0 then
    s.targetAlpha = 0
  elseif stacks == 1 then
    s.targetAlpha = 0.82
  elseif stacks == 2 then
    s.targetAlpha = 0.92
  else
    s.targetAlpha = 1.0
  end

  -- Fast smooth fade-in, silky fade-out
  local speed = (s.targetAlpha > s.displayAlpha) and 10.5 or 6.0
  s.displayAlpha = s.displayAlpha + (s.targetAlpha - s.displayAlpha) * math.min(1, dt * speed)
  if math.abs(s.targetAlpha - s.displayAlpha) < 0.004 then
    s.displayAlpha = s.targetAlpha
  end

  -- Decay transient gain flash
  if s.gainFlash > 0 then
    s.gainFlash = math.max(0, s.gainFlash - dt * 2.8)
  end

  -- Breathing oscillations
  local phaseOffset = (s.side == "right") and 1.1 or 0
  local breathe = 0.5 + 0.5 * math.sin(animClock * (isMax and 6.2 or 2.6) + phaseOffset)
  local runePulse = 0.5 + 0.5 * math.sin(animClock * (isMax and 4.4 or 1.9) + phaseOffset + 1.5)
  local swapHeartbeat = ((isMax or swapState == "swap_seal") and cfg.showSwapCue) and (0.5 + 0.5 * math.sin(animClock * 9.5)) or 0
  local isSwapBack = (swapState == "swap_back") and (cfg.showSwapBackCue ~= false) and (slot and slot.returnSealKey ~= nil)
  local swapBackPulse = isSwapBack and (0.5 + 0.5 * math.sin(animClock * 10.5)) or 0
  local returnMeta = isSwapBack and echoMeta(slot.returnSealKey) or nil

  -- Shift tint subtly toward incandescent accent/white when 3-stack ready,
  -- or cross-tint toward primary seal color on 1-stack cash-in swap-back cue.
  local baseR, baseG, baseB = baseCol[1], baseCol[2], baseCol[3]
  local coreR, coreG, coreB = coreCol[1], coreCol[2], coreCol[3]
  if swapState == "swap_seal" and cfg.showSwapCue then
    local mix = 0.25 + 0.35 * swapHeartbeat
    baseR = baseR + (accentCol[1] - baseR) * mix
    baseG = baseG + (accentCol[2] - baseG) * mix
    baseB = baseB + (accentCol[3] - baseB) * mix
  elseif swapState == "swing_unleash" and cfg.showSwapCue then
    local mix = 0.45 + 0.35 * swapHeartbeat
    baseR = baseR + (1 - baseR) * mix
    baseG = baseG + (1 - baseG) * mix
    baseB = baseB + (1 - baseB) * mix
  elseif isSwapBack and returnMeta then
    local rc = returnMeta.color
    local mix = 0.28 + 0.52 * swapBackPulse
    baseR = baseR + (rc[1] - baseR) * mix
    baseG = baseG + (rc[2] - baseG) * mix
    baseB = baseB + (rc[3] - baseB) * mix
  end

  local vis = s.displayAlpha * globalAlpha
  if vis > 0.005 then
    -- Progressive 3-segment stack tracker (1/3 -> 2/3 -> 3/3)
    for i = 1, MAX_STACKS do
      if s.segPop[i] > 0 then
        s.segPop[i] = math.max(0, s.segPop[i] - dt * 3.4)
      end
      local seg = s.segs[i]
      local lit = (i <= stacks) or (unlocked and stacks == 0)
      if lit then
        local sbZoom = (isSwapBack and i == 1) and (0.028 * swapBackPulse) or 0
        local segZoom = 1.0 + 0.04 * s.segPop[i] + (isMax and (0.014 * breathe) or 0) + sbZoom
        seg:SetSize(ARC_W * segZoom, ARC_H * segZoom)
        seg:ClearAllPoints()
        seg:SetPoint("CENTER", s.frame, "CENTER", 0, 0)
        if isMax then
          seg:SetVertexColor(coreR, coreG, coreB)
        else
          seg:SetVertexColor(baseR, baseG, baseB)
        end
        local sbAlpha = (isSwapBack and i == 1) and (0.20 * swapBackPulse) or 0
        local segA = clamp(vis * (0.76 + 0.16 * breathe + 0.35 * s.segPop[i] + sbAlpha) * glowMult, 0, 1)
        seg:SetAlpha(segA)
        seg:Show()
      elseif stacks > 0 then
        -- Faint unlit segment socket so 1/3 and 2/3 read clearly as a 3-stack cadence
        seg:SetSize(ARC_W, ARC_H)
        seg:ClearAllPoints()
        seg:SetPoint("CENTER", s.frame, "CENTER", 0, 0)
        seg:SetVertexColor(baseR * 0.45, baseG * 0.45, baseB * 0.45)
        seg:SetAlpha(clamp(vis * 0.14, 0, 1))
        seg:Show()
      else
        seg:SetAlpha(0)
      end
    end

    -- Full Spell Activation Overlay lightup ignites at 3 stacks (or faint preview when unlocked)
    if isMax or unlocked then
      local saoMult = isMax and 1.0 or 0.35
      local baseA = clamp(vis * saoMult * (0.68 + 0.22 * breathe + 0.38 * s.gainFlash) * glowMult, 0, 1)
      s.base:SetVertexColor(coreR, coreG, coreB)
      s.base:SetAlpha(baseA)
      s.base:Show()

      local runeA = clamp(vis * saoMult * (0.52 + 0.38 * runePulse + 0.40 * s.gainFlash) * glowMult, 0, 1)
      s.runes:SetVertexColor(baseR, baseG, baseB)
      s.runes:SetAlpha(runeA)
      s.runes:Show()

      local flareA = clamp(vis * saoMult * (0.55 + 0.35 * breathe + 0.45 * s.gainFlash + 0.24 * swapHeartbeat) * glowMult, 0, 1)
      s.flare:SetVertexColor(baseR, baseG, baseB)
      s.flare:SetAlpha(flareA)
      s.flare:Show()

      local arcZoom = 1.0 + 0.045 * s.gainFlash + (isMax and (0.014 * breathe) or 0)
      s.base:SetSize(ARC_W * arcZoom, ARC_H * arcZoom)
      s.base:ClearAllPoints()
      s.base:SetPoint("CENTER", s.frame, "CENTER", 0, 0)
      s.flare:SetSize(ARC_W * (arcZoom + 0.03 * swapHeartbeat), ARC_H * (arcZoom + 0.02 * swapHeartbeat))
      s.flare:ClearAllPoints()
      s.flare:SetPoint("CENTER", s.frame, "CENTER", 0, 0)
    else
      s.base:SetAlpha(0)
      s.runes:SetAlpha(0)
      s.flare:SetAlpha(0)
    end
  else
    for i = 1, MAX_STACKS do
      s.segs[i]:SetAlpha(0)
    end
    s.base:SetAlpha(0)
    s.runes:SetAlpha(0)
    s.flare:SetAlpha(0)
  end

  -- Holy Power diamond pips
  local showPips = cfg.showPips and (stacks > 0 or unlocked)
  for i = 1, MAX_STACKS do
    if s.pipPop[i] > 0 then
      s.pipPop[i] = math.max(0, s.pipPop[i] - dt * 3.8)
    end
    local bg = s.pipBgs[i]
    local gem = s.pips[i]
    if showPips and vis > 0.01 then
      local filled = (i <= stacks)
      bg:SetAlpha(clamp(vis * (filled and 0.55 or 0.40), 0, 1))
      bg:Show()
      if filled then
        local sbPop = (isSwapBack and i == 1) and (0.20 * swapBackPulse) or 0
        local popScale = 1.0 + 0.48 * s.pipPop[i] + (isMax and 0.10 * breathe or 0) + sbPop
        gem:SetSize(PIP_SIZE * popScale, PIP_SIZE * popScale)
        local gr, gg, gb
        if isSwapBack and i == 1 and returnMeta then
          local rpc = returnMeta.pipColor
          local mix = 0.35 + 0.55 * swapBackPulse
          gr = pipCol[1] + (rpc[1] - pipCol[1]) * mix
          gg = pipCol[2] + (rpc[2] - pipCol[2]) * mix
          gb = pipCol[3] + (rpc[3] - pipCol[3]) * mix
        else
          gr = pipCol[1] + (1 - pipCol[1]) * (isMax and 0.35 * swapHeartbeat or 0)
          gg = pipCol[2] + (1 - pipCol[2]) * (isMax and 0.35 * swapHeartbeat or 0)
          gb = pipCol[3] + (1 - pipCol[3]) * (isMax and 0.35 * swapHeartbeat or 0)
        end
        gem:SetVertexColor(gr, gg, gb)
        gem:SetAlpha(clamp(vis * (0.85 + 0.15 * breathe), 0, 1))
        gem:Show()
      else
        gem:SetAlpha(0)
      end
    else
      bg:SetAlpha(0)
      gem:SetAlpha(0)
    end
  end

  -- Swap-back directional prompt next to the 1st lit pip after a 1-swing cash-in
  if isSwapBack and returnMeta and vis > 0.02 then
    local rKey = slot.returnSealKey
    local rSide = (cfg.sideMap and cfg.sideMap[rKey]) or returnMeta.defaultSide or "left"
    if s.lastSwapBackKey ~= rKey or s.lastSwapBackDir ~= rSide then
      s.lastSwapBackKey = rKey
      s.lastSwapBackDir = rSide
      local shortName = (returnMeta.sealName or returnMeta.name or rKey):gsub("^Seal of the ", ""):gsub("^Seal of ", "")
      if rSide == "left" then
        s.swapBackText:SetText("<< " .. shortName)
      else
        s.swapBackText:SetText(shortName .. " >>")
      end
    end
    local rpc = returnMeta.pipColor
    s.swapBackText:SetTextColor(rpc[1], rpc[2], rpc[3])
    s.swapBackText:SetAlpha(clamp(vis * (0.68 + 0.32 * swapBackPulse), 0, 1))
    s.swapBackText:Show()
  else
    s.swapBackText:Hide()
  end

  -- Optional subtle numeric countdown (only when non-secret plain expirationTime present)
  if cfg.showTimer and slot and slot.expirationTime and slot.expirationTime > 0 and type(GetTime) == "function" then
    local rem = slot.expirationTime - GetTime()
    if rem > 0.05 then
      s.timerText:SetText(rem < 4 and string.format("%.1f", rem) or string.format("%d", math.ceil(rem)))
      s.timerText:SetTextColor(coreR, coreG, coreB, clamp(vis, 0, 1))
      s.timerText:Show()
    else
      s.timerText:Hide()
    end
  else
    s.timerText:Hide()
  end

  -- Unleash radial shockwave halo burst
  if s.unleashAge >= 0 then
    s.unleashAge = s.unleashAge + dt
    local u = s.unleashAge / s.unleashDur
    if u >= 1 then
      s.unleashAge = -1
      s.halo:Hide()
    else
      local ease = 1 - (1 - u) * (1 - u) * (1 - u)
      local startSz = s.unleashWasMax and 90 or 64
      local endSz = s.unleashWasMax and 340 or 230
      local sz = startSz + (endSz - startSz) * ease
      local alpha = (1 - u) * (1 - u) * (s.unleashWasMax and 0.96 or 0.68) * globalAlpha
      local uc = s.unleashColor
      s.halo:SetSize(sz, sz)
      s.halo:SetVertexColor(uc[1], uc[2], uc[3])
      s.halo:SetAlpha(clamp(alpha, 0, 1))
      s.halo:Show()
    end
  end

  -- Particles
  if stacks > 0 then
    s.particles:EmitAmbient(dt, stacks, density, baseCol, coreCol, swapState)
  end
  s.particles:Update(dt)
end

local function applyAlertMode(mode)
  if not missingWidget or missingWidget.mode == mode then
    return
  end
  missingWidget.mode = mode
  if mode == "crusader" then
    missingWidget.halo:SetVertexColor(1.00, 0.56, 0.48)
    missingWidget.socket:SetVertexColor(1.00, 0.78, 0.44)
    missingWidget.gem:SetVertexColor(1.00, 0.74, 0.26)
    missingWidget.label:SetTextColor(1.00, 0.88, 0.46)
    missingWidget.label:SetText("SWAP SEAL")
    missingWidget.subLabel:SetTextColor(1.00, 0.72, 0.58)
    missingWidget.subLabel:SetText("Crusader Applied")
  else
    missingWidget.halo:SetVertexColor(1.00, 0.32, 0.14)
    missingWidget.socket:SetVertexColor(1.00, 0.56, 0.30)
    missingWidget.gem:SetVertexColor(1.00, 0.30, 0.14)
    missingWidget.label:SetTextColor(1.00, 0.78, 0.36)
    missingWidget.label:SetText("NO SEAL")
    missingWidget.subLabel:SetText("")
  end
end

local function updateMissingVisual(dt, cfg)
  if not missingWidget then
    return
  end
  local wantCrusader = (crusaderSwapFlag and cfg.showCrusaderSwap ~= false)
  local wantMissing = (missingSealFlag and cfg.showMissingSeal ~= false)
  if wantCrusader then
    applyAlertMode("crusader")
  elseif wantMissing or unlocked then
    applyAlertMode("missing")
  end

  local wantShow = wantCrusader or wantMissing
  local target = wantShow and 1.0 or (unlocked and 0.40 or 0.0)
  local speed = (target > missingDisplayAlpha) and 10.5 or 7.0
  missingDisplayAlpha = missingDisplayAlpha + (target - missingDisplayAlpha) * math.min(1, dt * speed)
  if math.abs(target - missingDisplayAlpha) < 0.004 then
    missingDisplayAlpha = target
  end

  local vis = missingDisplayAlpha * (cfg.alpha or 0.95)
  if vis > 0.006 then
    local rate = (missingWidget.mode == "crusader") and 9.2 or 7.5
    local pulse = 0.5 + 0.5 * math.sin(animClock * rate)
    local haloSz = 70 + 20 * pulse
    missingWidget.halo:SetSize(haloSz, haloSz)
    missingWidget.halo:SetAlpha(clamp(vis * (0.40 + 0.36 * pulse), 0, 1))
    missingWidget.socket:SetAlpha(clamp(vis * 0.85, 0, 1))
    local gemSz = 20 + 6 * pulse
    missingWidget.gem:SetSize(gemSz, gemSz)
    missingWidget.gem:SetAlpha(clamp(vis * (0.62 + 0.36 * pulse), 0, 1))
    missingWidget.label:SetAlpha(clamp(vis * (0.78 + 0.22 * pulse), 0, 1))
    if missingWidget.mode == "crusader" then
      missingWidget.subLabel:SetAlpha(clamp(vis * (0.70 + 0.25 * pulse), 0, 1))
    else
      missingWidget.subLabel:SetAlpha(0)
    end
    missingWidget.frame:Show()
  else
    missingWidget.frame:Hide()
  end
end

function Overlay._Tick(dt)
  local cfg = currentDB or ns.DEFAULTS
  updateSideVisual(sides.left, dt, cfg)
  updateSideVisual(sides.right, dt, cfg)
  updateMissingVisual(dt, cfg)
  stopDriverIfIdle()
end

function Overlay.ApplyLayout(db)
  if not rootFrame then
    return
  end
  currentDB = db or currentDB or ns.DEFAULTS
  local scale = currentDB.scale or 1.0
  local spacing = currentDB.spacing or 175
  local offsetY = currentDB.offsetY or 12

  rootFrame:SetScale(scale)

  sides.left.frame:ClearAllPoints()
  sides.left.frame:SetPoint("CENTER", rootFrame, "CENTER", -spacing, offsetY)

  sides.right.frame:ClearAllPoints()
  sides.right.frame:SetPoint("CENTER", rootFrame, "CENTER", spacing, offsetY)

  if missingWidget then
    missingWidget.frame:ClearAllPoints()
    missingWidget.frame:SetPoint("CENTER", rootFrame, "CENTER", 0, offsetY - 134)
  end
end

function Overlay.Init(db)
  if rootFrame then
    Overlay.ApplyLayout(db)
    return
  end
  currentDB = db or ns.DEFAULTS

  rootFrame = CreateFrame("Frame", "ShadowOfRetributionRoot", UIParent)
  rootFrame:SetAllPoints(UIParent)
  rootFrame:SetFrameStrata("MEDIUM")
  rootFrame:EnableMouse(false)

  -- Subtle symmetry guide lines shown only in /sor lock unlock mode
  guideFrame = CreateFrame("Frame", nil, UIParent)
  guideFrame:SetAllPoints(UIParent)
  guideFrame:SetFrameStrata("BACKGROUND")
  local vLine = guideFrame:CreateTexture(nil, "ARTWORK")
  vLine:SetWidth(1)
  vLine:SetPoint("TOP", guideFrame, "TOP", 0, 0)
  vLine:SetPoint("BOTTOM", guideFrame, "BOTTOM", 0, 0)
  vLine:SetColorTexture(1, 0.82, 0.25, 0.45)
  local hLine = guideFrame:CreateTexture(nil, "ARTWORK")
  hLine:SetHeight(1)
  hLine:SetPoint("LEFT", guideFrame, "LEFT", 0, 0)
  hLine:SetPoint("RIGHT", guideFrame, "RIGHT", 0, 0)
  hLine:SetColorTexture(1, 0.82, 0.25, 0.25)
  guideFrame:Hide()

  sides.left = createSideFrame("left")
  sides.right = createSideFrame("right")
  missingWidget = createMissingWidget()
  Overlay.ApplyLayout(currentDB)
end

function Overlay.Update(leftSlot, rightSlot, db, status)
  if not rootFrame then
    return
  end
  currentDB = db or currentDB or ns.DEFAULTS
  sides.left.slot = leftSlot
  sides.right.slot = rightSlot
  missingSealFlag = (status ~= nil and status.missingSeal == true)
  crusaderSwapFlag = (status ~= nil and status.crusaderSwap == true)
  if leftSlot and leftSlot.key then
    sides.left.lastEchoKey = leftSlot.key
  end
  if rightSlot and rightSlot.key then
    sides.right.lastEchoKey = rightSlot.key
  end
  ensureDriverActive()
end

function Overlay.OnStackGain(side, echoKey, stacks, isMax, db)
  local s = sides[side]
  if not s then return end
  currentDB = db or currentDB or ns.DEFAULTS
  s.lastEchoKey = echoKey or s.lastEchoKey
  s.gainFlash = isMax and 1.0 or (stacks == 2 and 0.65 or 0.45)
  if stacks >= 1 and stacks <= MAX_STACKS then
    s.pipPop[stacks] = 1.0
    s.segPop[stacks] = 1.0
  end
  local meta = echoMeta(echoKey)
  s.particles:EmitGainBurst(stacks, currentDB.particleDensity or 1.0, meta.color, meta.coreColor)
  ensureDriverActive()
end

function Overlay.OnUnleash(side, echoKey, wasMax, db)
  local s = sides[side]
  if not s then return end
  currentDB = db or currentDB or ns.DEFAULTS
  local meta = echoMeta(echoKey)
  s.unleashAge = 0
  s.unleashDur = wasMax and 0.56 or 0.40
  s.unleashWasMax = (wasMax == true)
  s.unleashColor = wasMax and meta.coreColor or meta.color
  s.particles:EmitUnleashBurst(wasMax, currentDB.particleDensity or 1.0, meta.color, meta.coreColor)
  ensureDriverActive()
end

function Overlay.ToggleUnlock(db)
  currentDB = db or currentDB or ns.DEFAULTS
  unlocked = not unlocked
  if guideFrame then
    if unlocked then
      guideFrame:Show()
    else
      guideFrame:Hide()
    end
  end
  for _, name in ipairs({ "left", "right" }) do
    local s = sides[name]
    if s then
      s.frame:EnableMouse(unlocked)
      if unlocked then
        s.dragBox:Show()
        s.dragLabel:Show()
      else
        s.dragBox:Hide()
        s.dragLabel:Hide()
      end
    end
  end
  if unlocked then
    ensureDriverActive()
  else
    stopDriverIfIdle()
  end
  return unlocked
end

function Overlay.IsUnlocked()
  return unlocked
end
