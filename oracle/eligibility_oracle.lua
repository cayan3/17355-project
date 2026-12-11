-- Run the game's IsTraitEligible and HasTraitRequirements on mock game states.
--
--   lua oracle/eligibility_oracle.lua evidence/eligibility_states.lua [ScriptsDir] \
--       > evidence/eligibility_results.json
--
-- Game data is merged by the game's own ProcessDataInheritance, the same way
-- SetupRunData does it in the actual code. Calls are run in strict mode
-- (oracle/game_env.lua) to ensure each result/verdict comes from the actual
-- game code combined with the generated game state. (Other than the three
-- load-time stubs), two global variables are set manually because they're
-- read by the eligibility code: verboseLogging (for debugging) and
-- SessionMapState (a per-frame counter that IsGameStateEligible increments).

local here = arg[0]:match("^(.*)/[^/]*$") or "."
local env = dofile(here .. "/game_env.lua")
local input = dofile(arg[1] or "evidence/eligibility_states.lua")
local SCRIPTS = env.scripts_dir(arg[2])
local info = env.load(SCRIPTS)

for name, data in pairs(TraitData) do
	data.Name = name
	ProcessDataInheritance(data, TraitData)
end

verboseLogging = false
SessionMapState = { RequirementChecksThisFrame = 0 }
CurrentRun, GameState = false, false
env.strict()

local functions = {
	IsTraitEligible = env.source_of(IsTraitEligible),
	HasTraitRequirements = env.source_of(HasTraitRequirements),
	IsGameStateEligible = env.source_of(IsGameStateEligible),
}

local eligible, prereq, errors = {}, {}, {}
local isRule = {}
for _, b in ipairs(input.rules) do isRule[b] = true end
for _, b in ipairs(input.boons) do eligible[b] = {}; if isRule[b] then prereq[b] = {} end end

local function verdict(ok, result, b, i, fn)
	if ok then return result and "1" or "0" end
	if #errors < 20 then errors[#errors + 1] = { boon = b, state = i - 1, fn = fn, error = tostring(result) } end
	return "E"
end

for i, state in ipairs(input.states) do
	CurrentRun = state.CurrentRun
	GameState = state.GameState
	for _, b in ipairs(input.boons) do
		local ok, r = pcall(IsTraitEligible, TraitData[b])
		eligible[b][i] = verdict(ok, r, b, i, "IsTraitEligible")
		if isRule[b] then
			ok, r = pcall(HasTraitRequirements, b)
			prereq[b][i] = verdict(ok, r, b, i, "HasTraitRequirements")
		end
	end
end

local function join(t) local out = {} for b, v in pairs(t) do out[b] = table.concat(v) end return out end

print(env.encode({
	lua = _VERSION,
	loaded = info.loaded,
	load_failures = info.load_failures,
	functions = functions,
	states = #input.states,
	eligible = join(eligible),
	prereq = join(prereq),
	errors = errors,
}))
