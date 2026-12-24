-- Sets picture settings that palkit's tuner asks for while the game runs. Each option is one
-- setting; without the option the setting is left to the game. Only settings that the game's own
-- quality menu also changes while playing are listed.
--
-- The engine ranks who set a value: a command, as used here, outranks the menu. So once this
-- module has touched a setting, the menu cannot change that one again until the game is restarted.
-- Going back means setting the value the game had before.
--
-- palkit sends the time with its values and repeats it. Values with an old time are given back, so
-- nothing stays when palkit is closed by force. Values written by hand have no time and stay.
local FRESH = 120 -- seconds
local SETTINGS = { -- name in palkit, name in the engine, lowest, highest
    { "bloom", "r.BloomQuality", 0, 5 },
    { "capsule-shadows", "r.CapsuleShadows", 0, 1 },
    { "character-detail", "r.SkeletalMeshLODBias", 0, 1 },
    { "depth-of-field", "r.DepthOfFieldQuality", 0, 4 },
    { "distance-field-ao", "r.DistanceFieldAO", 0, 1 },
    { "foliage-density", "foliage.DensityScale", 0, 1 },
    { "grass-density", "grass.densityScale", 0, 1 },
    { "lens-flare", "r.LensFlareQuality", 0, 3 },
    { "light-shafts", "r.LightShaftQuality", 0, 1 },
    { "motion-blur", "r.MotionBlurQuality", 0, 4 },
    { "refraction", "r.RefractionQuality", 0, 3 },
    { "screen-reflections", "r.SSR.Quality", 0, 4 },
    { "shadow-cascades", "r.Shadow.CSM.MaxCascades", 1, 4 },
    { "shadow-distance", "r.Shadow.DistanceScale", 0.4, 1 },
    { "shadow-resolution", "r.Shadow.MaxResolution", 256, 4096 },
    { "texture-filtering", "r.MaxAnisotropy", 0, 16 },
    { "translucent-lighting", "r.TranslucencyLightingVolumeDim", 24, 64 },
    { "volumetric-fog", "r.VolumetricFog", 0, 1 },
}

local live = {
    id = "live-settings",
    kind = "optimization",
    sides = { client = true, listen = true, server = true },
    budget = 1,
    interval = 1,
    live_options = true,
    options = {},
}
for _, row in ipairs(SETTINGS) do
    live.options[row[1]] = { type = "number", min = row[3], max = row[4] }
end
live.options["set-at"] = { type = "number", min = 0, max = 100000000000 }

function live.start(ctx)
    ctx.state = { set = {} }
end

-- One setting a turn, so that a set of changes is spread over some seconds.
function live.step(ctx)
    local set, opts = ctx.state.set, ctx.opts
    if opts["set-at"] and math.abs(os.time() - opts["set-at"]) > FRESH then opts = {} end
    for _, row in ipairs(SETTINGS) do
        local id, cvar, want = row[1], row[2], opts[row[1]]
        if want ~= set[id] then
            ctx.at("setting " .. cvar)
            local back = want == nil
            ctx.set_cvar(cvar, back and ctx.original(cvar) or want)
            set[id] = want
            ctx.action(id, back and ctx.original(cvar) or want, back and "given back" or "asked for by the tuner")
            return
        end
    end
end

function live.stop(ctx)
    ctx.state = {} -- the runtime puts every changed setting back
end

return live
