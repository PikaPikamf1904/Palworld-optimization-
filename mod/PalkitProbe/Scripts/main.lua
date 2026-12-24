-- PalkitProbe: logs the live value of every palkit setting, then does nothing else.
-- Diagnostic only. Remove it, and UE4SS, before benchmarking anything but the
-- "framework" arm. It never changes a value.

local NAMES = {
    "s.LevelStreamingActorsUpdateTimeLimit",
    "s.PriorityAsyncLoadingExtraTime",
    "gc.TimeBetweenPurgingPendingKillObjects",
    "r.VolumetricFog",
    "r.VolumetricCloud",
    "r.Shadow.MaxResolution",
    "r.Shadow.CSM.MaxCascades",
    "r.Shadow.DistanceScale",
    "r.ContactShadows",
    "r.CapsuleShadows",
    "r.DistanceFieldAO",
    "r.AmbientOcclusionLevels",
    "r.SSR.Quality",
    "r.Lumen.DiffuseIndirect.Allow",
    "r.Lumen.Reflections.Allow",
    "r.DepthOfFieldQuality",
    "r.MotionBlurQuality",
    "r.LensFlareQuality",
    "r.RefractionQuality",
    "r.TranslucencyLightingVolumeDim",
    "r.MaxAnisotropy",
    "foliage.DensityScale",
    "r.Streaming.PoolSize",
    "r.TSR.History.UpdateQuality",
    "grass.CullDistanceScale",
    "r.VolumetricCloud.ViewRaySampleMaxCount",
    "r.Streaming.AmortizeCPUToGPUCopy",
    "r.Streaming.MaxNumTexturesToStreamPerFrame",
    "r.PSOPrecaching",
    "grass.densityScale",
    "r.BloomQuality",
    "r.LightShaftQuality",
    "r.SkeletalMeshLODBias",
}

local function report()
    local library = StaticFindObject("/Script/Engine.Default__KismetSystemLibrary")
    if not library or not library:IsValid() then
        print("[palkit] error: KismetSystemLibrary not found\n")
        return
    end
    for _, name in ipairs(NAMES) do
        local ok, value = pcall(function() return library:GetConsoleVariableFloatValue(name) end)
        if ok and type(value) == "number" then
            print(string.format("[palkit] %s=%.4f\n", name, value))
        else
            print(string.format("[palkit] %s=unreadable\n", name))
        end
    end
    print("[palkit] done\n")
end

-- Once after start-up, and again on F10 because the graphics menu can change values later.
ExecuteWithDelay(60000, function() ExecuteInGameThread(report) end)
RegisterKeyBind(Key.F10, function() ExecuteInGameThread(report) end)
