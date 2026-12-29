--[[
  Purpose: Zero-GC additive particle emitter pool aligned to each SAO crescent arc.
           Spawns rising holy motes/sparks along the curve and radial unleash bursts.
  Deps: ns.MEDIA_PATH, math
  Public: ns.Particles.CreatePool(parent, side, width, height)
]]

local addonName, ns = ...
ns = ns or {}

local Particles = {}
ns.Particles = Particles

local POOL_SIZE = 38
local TWO_PI = math.pi * 2

local function randRange(lo, hi)
  return lo + math.random() * (hi - lo)
end

-- Sample a point along the crescent spine in parent-centered coordinates (dx, dy).
-- Matches the curvature baked into media/arc_base.tga by scripts/gen_media.py.
local function sampleArcPoint(side, width, height, along)
  -- along in [-0.90, 0.90] (-1 bottom, +1 top)
  local maxTheta = 0.86
  local theta = along * maxTheta
  local targetR = 1.14 - 0.06 * (along * along)
  local xNorm = 1.38 - (targetR * math.cos(theta)) / 1.48 -- u in [0, 1] for left arc
  local yNorm = 0.5 - (targetR * math.sin(theta)) / 2.18  -- v in [0, 1] bottom-up

  local px = (xNorm - 0.5) * width
  local py = (yNorm - 0.5) * height
  local nx = -math.cos(theta) -- outward normal for left side
  local ny = -math.sin(theta) -- WoW bottom-up Y matches negative sin(theta)

  if side == "right" then
    px = -px
    nx = -nx
  end
  return px, py, nx, ny
end

function Particles.CreatePool(parent, side, width, height)
  local pool = {
    parent = parent,
    side = side,
    width = width,
    height = height,
    items = {},
    activeCount = 0,
    spawnAccum = 0,
  }

  local sparkTex = ns.MEDIA_PATH .. "spark.tga"
  local moteTex = ns.MEDIA_PATH .. "mote.tga"

  for i = 1, POOL_SIZE do
    local tex = parent:CreateTexture(nil, "OVERLAY")
    tex:SetBlendMode("ADD")
    tex:SetTexture(sparkTex)
    tex:Hide()
    pool.items[i] = {
      tex = tex,
      kind = "spark",
      active = false,
      age = 0,
      life = 1,
      x = 0,
      y = 0,
      vx = 0,
      vy = 0,
      ax = 0,
      ay = 0,
      sizeStart = 12,
      sizeEnd = 4,
      alphaMax = 1,
      r = 1,
      g = 1,
      b = 1,
      phase = 0,
      twinkle = 0,
      sparkTex = sparkTex,
      moteTex = moteTex,
    }
  end

  local function acquire()
    for i = 1, POOL_SIZE do
      local p = pool.items[i]
      if not p.active then
        p.active = true
        pool.activeCount = pool.activeCount + 1
        return p
      end
    end
    return nil
  end

  local function configureParticle(p, opts)
    p.age = 0
    p.life = opts.life or 0.8
    p.x = opts.x or 0
    p.y = opts.y or 0
    p.vx = opts.vx or 0
    p.vy = opts.vy or 0
    p.ax = opts.ax or 0
    p.ay = opts.ay or 0
    p.sizeStart = opts.sizeStart or 14
    p.sizeEnd = opts.sizeEnd or 3
    p.alphaMax = opts.alphaMax or 0.9
    p.r = opts.r or 1
    p.g = opts.g or 1
    p.b = opts.b or 1
    p.phase = randRange(0, TWO_PI)
    p.twinkle = opts.twinkle or 0
    local wantKind = opts.kind or "spark"
    if p.kind ~= wantKind then
      p.kind = wantKind
      p.tex:SetTexture(wantKind == "mote" and p.moteTex or p.sparkTex)
    end
    p.tex:SetVertexColor(p.r, p.g, p.b)
    p.tex:SetAlpha(0)
    p.tex:SetSize(p.sizeStart, p.sizeStart)
    p.tex:ClearAllPoints()
    p.tex:SetPoint("CENTER", pool.parent, "CENTER", p.x, p.y)
    p.tex:Show()
  end

  function pool:EmitAmbient(dt, stacks, density, color, coreColor, swapState)
    if stacks <= 0 or density <= 0 then
      return
    end
    local rate = 0
    if stacks == 1 then
      rate = 2.8 * density
    elseif stacks == 2 then
      rate = 8.5 * density
    else
      rate = (swapState == "swing_unleash" and 24 or 19) * density
    end
    self.spawnAccum = self.spawnAccum + dt * rate
    local maxPerTick = 4
    local spawned = 0
    while self.spawnAccum >= 1 and spawned < maxPerTick do
      self.spawnAccum = self.spawnAccum - 1
      spawned = spawned + 1
      local p = acquire()
      if not p then
        self.spawnAccum = 0
        break
      end
      local alongMin = (stacks >= 3) and -0.82 or (stacks == 2 and -0.28 or 0.28)
      local along = randRange(alongMin, 0.82)
      local x, y, nx, ny = sampleArcPoint(self.side, self.width, self.height, along)
      local jitter = randRange(-10, 10)
      local useSpark = (stacks >= 3 and math.random() < 0.72) or (stacks == 2 and math.random() < 0.45)
      local useCore = useSpark and (math.random() < 0.48)
      local c = useCore and coreColor or color
      local outSpeed = (stacks >= 3) and randRange(12, 34) or randRange(4, 16)
      local riseSpeed = (stacks >= 3) and randRange(34, 72) or randRange(18, 42)
      configureParticle(p, {
        kind = useSpark and "spark" or "mote",
        x = x + nx * jitter,
        y = y + ny * jitter * 0.5,
        vx = nx * outSpeed + randRange(-8, 8),
        vy = riseSpeed + ny * 8,
        ax = nx * (stacks >= 3 and 14 or 4),
        ay = (stacks >= 3) and 22 or 10,
        life = useSpark and randRange(0.45, 0.88) or randRange(0.85, 1.45),
        sizeStart = useSpark and randRange(stacks >= 3 and 14 or 10, stacks >= 3 and 28 or 18) or randRange(10, 18),
        sizeEnd = useSpark and 2 or 6,
        alphaMax = useSpark and (stacks >= 3 and 0.95 or 0.72) or 0.52,
        r = c[1],
        g = c[2],
        b = c[3],
        twinkle = useSpark and 16 or 5,
      })
    end
  end

  function pool:EmitGainBurst(stacks, density, color, coreColor)
    if density <= 0 then
      return
    end
    local baseCount = (stacks >= 3) and 16 or (stacks == 2 and 9 or 5)
    local count = math.max(2, math.floor(baseCount * math.min(density, 1.5) + 0.5))
    for i = 1, count do
      local p = acquire()
      if not p then
        break
      end
      local alongMin = (stacks >= 3) and -0.78 or (stacks == 2 and -0.28 or 0.28)
      local alongMax = (stacks >= 3) and 0.78 or (stacks == 2 and 0.28 or 0.82)
      local along = randRange(alongMin, alongMax)
      local x, y, nx, ny = sampleArcPoint(self.side, self.width, self.height, along)
      local speed = randRange(stacks >= 3 and 36 or 18, stacks >= 3 and 96 or 48)
      local c = (i % 2 == 0) and coreColor or color
      configureParticle(p, {
        kind = "spark",
        x = x,
        y = y,
        vx = nx * speed + randRange(-22, 22),
        vy = randRange(12, 68) + ny * 18,
        ax = -nx * 24,
        ay = 14,
        life = randRange(0.38, 0.72),
        sizeStart = randRange(stacks >= 3 and 18 or 12, stacks >= 3 and 34 or 22),
        sizeEnd = 2,
        alphaMax = 1.0,
        r = c[1],
        g = c[2],
        b = c[3],
        twinkle = 20,
      })
    end
  end

  function pool:EmitUnleashBurst(wasMax, density, color, coreColor)
    if density <= 0 then
      return
    end
    local baseCount = wasMax and 24 or 14
    local count = math.max(4, math.floor(baseCount * math.min(density, 1.5) + 0.5))
    local cx, cy = sampleArcPoint(self.side, self.width, self.height, 0)
    for i = 1, count do
      local p = acquire()
      if not p then
        break
      end
      local angle = (i / count) * TWO_PI + randRange(-0.18, 0.18)
      local speed = randRange(wasMax and 68 or 42, wasMax and 185 or 110)
      local useArcOrigin = (i % 3 ~= 0)
      local ox, oy = cx, cy
      if useArcOrigin then
        ox, oy = sampleArcPoint(self.side, self.width, self.height, randRange(-0.72, 0.72))
      end
      local c = (i % 3 == 0) and coreColor or color
      configureParticle(p, {
        kind = (i % 4 == 0) and "mote" or "spark",
        x = ox,
        y = oy,
        vx = math.cos(angle) * speed,
        vy = math.sin(angle) * speed + 24,
        ax = -math.cos(angle) * speed * 1.15,
        ay = -math.sin(angle) * speed * 0.9,
        life = randRange(0.42, 0.80),
        sizeStart = randRange(wasMax and 20 or 14, wasMax and 38 or 24),
        sizeEnd = 2,
        alphaMax = 1.0,
        r = c[1],
        g = c[2],
        b = c[3],
        twinkle = 18,
      })
    end
  end

  function pool:Update(dt)
    if self.activeCount <= 0 then
      return
    end
    for i = 1, POOL_SIZE do
      local p = self.items[i]
      if p.active then
        p.age = p.age + dt
        if p.age >= p.life then
          p.active = false
          p.tex:Hide()
          self.activeCount = self.activeCount - 1
        else
          local u = p.age / p.life
          p.vx = p.vx + p.ax * dt
          p.vy = p.vy + p.ay * dt
          p.x = p.x + p.vx * dt
          p.y = p.y + p.vy * dt
          -- Fast fade-in, silky smooth decay
          local env = (u < 0.14) and (u / 0.14) or (1 - (u - 0.14) / 0.86)
          env = env * env
          local flicker = (p.twinkle > 0) and (0.78 + 0.22 * math.sin(p.phase + p.age * p.twinkle)) or 1
          local a = p.alphaMax * env * flicker
          local sz = p.sizeStart + (p.sizeEnd - p.sizeStart) * u
          p.tex:SetSize(sz, sz)
          p.tex:SetVertexColor(p.r, p.g, p.b)
          p.tex:SetAlpha(a)
          p.tex:ClearAllPoints()
          p.tex:SetPoint("CENTER", self.parent, "CENTER", p.x, p.y)
        end
      end
    end
  end

  function pool:HasActive()
    return self.activeCount > 0
  end

  function pool:Clear()
    for i = 1, POOL_SIZE do
      local p = self.items[i]
      if p.active then
        p.active = false
        p.tex:Hide()
      end
    end
    self.activeCount = 0
    self.spawnAccum = 0
  end

  return pool
end
