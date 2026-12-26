--[[
  Purpose: Secret-safe WoW Forever aura adapter and /sor probe diagnostic.
           NEVER registers COMBAT_LOG_EVENT_UNFILTERED.
           NEVER uses Classic UnitBuff/UnitDebuff.
           Guards every aura table/field with issecrettable/issecretvalue.
  Deps: ns.ECHO_ORDER, ns.ECHOES, ns.GetEchoSpellIDs, C_UnitAuras, C_Secrets
  Public: ns.Tracker.ReadSnapshot(db), ns.Tracker.HasUnsealedWrath(),
          ns.Tracker.Probe(db, printer)
]]

local addonName, ns = ...
ns = ns or {}

local Tracker = {}
ns.Tracker = Tracker

local function isSecretValue(v)
  return type(issecretvalue) == "function" and issecretvalue(v) == true
end

local function isSecretTable(t)
  return type(issecrettable) == "function" and issecrettable(t) == true
end

local function plainNumber(v)
  if isSecretValue(v) or type(v) ~= "number" then
    return nil
  end
  return v
end

local function plainString(v)
  if isSecretValue(v) or type(v) ~= "string" then
    return nil
  end
  return v
end

local function aurasAreSecret()
  if C_Secrets and type(C_Secrets.ShouldAurasBeSecret) == "function" then
    local ok, flag = pcall(C_Secrets.ShouldAurasBeSecret)
    if ok then
      if isSecretValue(flag) then
        return true
      end
      return flag == true
    end
  end
  return false
end

local function extractAuraData(aura)
  if aura == nil then
    return nil, false
  end
  if isSecretTable(aura) or isSecretValue(aura) then
    return nil, true
  end
  if type(aura) ~= "table" then
    return nil, false
  end

  local apps = aura.applications
  local dur = aura.duration
  local exp = aura.expirationTime
  local sid = aura.spellId
  local name = aura.name

  if isSecretValue(apps) or isSecretValue(dur) or isSecretValue(exp) then
    return nil, true
  end

  local stacks = plainNumber(apps)
  -- Some buffs report 0 stacks when present with 1 stack in edge builds.
  if stacks == nil or stacks < 1 then
    stacks = 1
  end

  return {
    stacks = stacks,
    duration = plainNumber(dur) or 0,
    expirationTime = plainNumber(exp) or 0,
    spellId = plainNumber(sid),
    name = plainString(name),
  }, false
end

local function queryBySpellID(spellID)
  if not C_UnitAuras or type(C_UnitAuras.GetPlayerAuraBySpellID) ~= "function" then
    return nil, false
  end
  local ok, aura = pcall(C_UnitAuras.GetPlayerAuraBySpellID, spellID)
  if not ok then
    return nil, false
  end
  return extractAuraData(aura)
end

local function queryBySpellName(spellName)
  if type(spellName) ~= "string" or spellName == "" then
    return nil, false
  end
  if not C_UnitAuras or type(C_UnitAuras.GetAuraDataBySpellName) ~= "function" then
    return nil, false
  end
  local ok, aura = pcall(C_UnitAuras.GetAuraDataBySpellName, "player", spellName, "HELPFUL")
  if not ok then
    return nil, false
  end
  return extractAuraData(aura)
end

local function findEcho(key, db)
  local meta = ns.ECHOES[key]
  if not meta then
    return nil, false
  end
  local ids = ns.GetEchoSpellIDs(key, db)
  for i = 1, #ids do
    local data, secret = queryBySpellID(ids[i])
    if secret then
      return nil, true
    end
    if data then
      return data, false
    end
  end
  -- Fallback by localized name (covers Echoes whose Forever ID isn't confirmed yet).
  local data, secret = queryBySpellName(meta.name)
  if secret then
    return nil, true
  end
  return data, false
end

local function findActiveSeal(db)
  local order = ns.ECHO_ORDER or {}
  for i = 1, #order do
    local key = order[i]
    local meta = ns.ECHOES[key]
    if meta then
      if meta.sealSpellIDs then
        for j = 1, #meta.sealSpellIDs do
          local data, secret = queryBySpellID(meta.sealSpellIDs[j])
          if secret then
            return nil, true
          end
          if data then
            return key, false
          end
        end
      end
      if meta.sealName then
        local data, secret = queryBySpellName(meta.sealName)
        if secret then
          return nil, true
        end
        if data then
          return key, false
        end
      end
    end
  end
  return nil, false
end

function Tracker.ReadSnapshot(db)
  if aurasAreSecret() then
    return {
      secret = true,
      echoes = {},
      activeSealKey = nil,
    }
  end

  local echoes = {}
  local order = ns.ECHO_ORDER or {}
  for i = 1, #order do
    local key = order[i]
    local data, secret = findEcho(key, db)
    if secret then
      return {
        secret = true,
        echoes = {},
        activeSealKey = nil,
      }
    end
    if data then
      echoes[key] = data
    end
  end

  local activeSealKey, sealSecret = findActiveSeal(db)
  if sealSecret then
    activeSealKey = nil
  end

  return {
    secret = false,
    echoes = echoes,
    activeSealKey = activeSealKey,
  }
end

function Tracker.HasUnsealedWrath()
  if type(IsPlayerSpell) == "function" then
    local ok, known = pcall(IsPlayerSpell, ns.UNSEALED_WRATH_SPELL_ID)
    if ok and not isSecretValue(known) then
      return known == true
    end
  end
  return nil
end

function Tracker.RequestSpellMetadata()
  if not C_Spell or type(C_Spell.RequestLoadSpellData) ~= "function" then
    return
  end
  pcall(C_Spell.RequestLoadSpellData, ns.UNSEALED_WRATH_SPELL_ID)
  local order = ns.ECHO_ORDER or {}
  for i = 1, #order do
    local meta = ns.ECHOES[order[i]]
    if meta and meta.spellIDs then
      for j = 1, #meta.spellIDs do
        pcall(C_Spell.RequestLoadSpellData, meta.spellIDs[j])
      end
    end
  end
end

-- Diagnostic only: invoked manually via /sor probe, never during combat loops.
function Tracker.Probe(db, emit)
  local printFn = emit or print
  local version, build, dateStr, toc = "", "", "", 0
  if type(GetBuildInfo) == "function" then
    version, build, dateStr, toc = GetBuildInfo()
  end
  printFn(string.format("Build: %s (%s) TOC=%s Date=%s", tostring(version), tostring(build), tostring(toc), tostring(dateStr)))
  printFn("ShouldAurasBeSecret(): " .. tostring(aurasAreSecret()))
  printFn("HasUnsealedWrath(1310735): " .. tostring(Tracker.HasUnsealedWrath()))
  printFn("C_UnitAuras.GetPlayerAuraBySpellID: " .. tostring(C_UnitAuras and type(C_UnitAuras.GetPlayerAuraBySpellID) == "function"))
  printFn("C_UnitAuras.GetAuraDataBySpellName: " .. tostring(C_UnitAuras and type(C_UnitAuras.GetAuraDataBySpellName) == "function"))

  local order = ns.ECHO_ORDER or {}
  printFn("--- Configured Echoes ---")
  for i = 1, #order do
    local key = order[i]
    local meta = ns.ECHOES[key]
    local data, secret = findEcho(key, db)
    if secret then
      printFn(string.format("  %s (%s): SECRET", key, meta.name))
    elseif data then
      printFn(string.format("  %s (%s): ACTIVE stacks=%d dur=%.1f id=%s", key, meta.name, data.stacks, data.duration, tostring(data.spellId)))
    else
      printFn(string.format("  %s (%s): absent (ids=%s)", key, meta.name, table.concat(ns.GetEchoSpellIDs(key, db), ",")))
    end
  end

  if C_UnitAuras and type(C_UnitAuras.GetAuraDataByIndex) == "function" and not aurasAreSecret() then
    printFn("--- Player HELPFUL Auras (Echo/Seal matches + summary) ---")
    local count = 0
    for idx = 1, 40 do
      local ok, aura = pcall(C_UnitAuras.GetAuraDataByIndex, "player", idx, "HELPFUL")
      if not ok or aura == nil then
        break
      end
      if isSecretTable(aura) or isSecretValue(aura) then
        printFn(string.format("  [%d] SECRET_TABLE", idx))
      elseif type(aura) == "table" then
        count = count + 1
        local name = plainString(aura.name) or "<secret>"
        local sid = plainNumber(aura.spellId)
        local apps = plainNumber(aura.applications)
        local dur = plainNumber(aura.duration)
        local lower = name:lower()
        if lower:find("echo", 1, true) or lower:find("seal", 1, true) or lower:find("unsealed", 1, true) then
          printFn(string.format("  [%d] MATCH id=%s name=%q stacks=%s dur=%s", idx, tostring(sid), name, tostring(apps), tostring(dur)))
        end
      end
    end
    printFn("  (scanned " .. tostring(count) .. " visible buffs)")
  else
    printFn("  (buff dump skipped: auras secret or GetAuraDataByIndex unavailable)")
  end
end
