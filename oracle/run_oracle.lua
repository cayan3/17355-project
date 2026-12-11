-- Checkpoint test: run the game's own prerequisite check (HasTraitRequirements)
-- on hand-built mock game states.
--
-- Loads the game's Lua files in two phases. First, while loading, an
-- undefined global would resolve to a no-op proxy and have its name written
-- down somewhere; this is because engine functions (Import, OnSpawn, etc) are
-- generally not available outside the game actually being launched. Then,
-- during the calls, the globals table becomes strict, so reading an undefined
-- name would cause an error. This ensures every result/verdict below must've
-- come from the game code plus the game state built here, i.e. not from a stub.
--
--   lua oracle/run_oracle.lua [ScriptsDir] > evidence/oracle_results.json

local SCRIPTS = arg[1] or ((os.getenv("HOME") or ".")
	.. "/Library/Application Support/Steam/steamapps/common/Hades II/Hades II.app/Contents/Resources/Content/Scripts")
if SCRIPTS:sub(-1) ~= "/" then SCRIPTS = SCRIPTS .. "/" end

-- JSON output, just enough for strings, numbers, booleans, arrays and maps.
local function encode(v)
	local t = type(v)
	if t == "string" then
		return '"' .. v:gsub('[%c"\\]', function(c) return string.format("\\u%04x", c:byte()) end) .. '"'
	elseif t == "number" or t == "boolean" then
		return tostring(v)
	elseif t == "nil" then
		return "null"
	elseif t == "table" then
		if #v > 0 or next(v) == nil then
			local out = {}
			for i = 1, #v do out[i] = encode(v[i]) end
			return "[" .. table.concat(out, ",") .. "]"
		end
		local keys = {}
		for k in pairs(v) do keys[#keys + 1] = tostring(k) end
		table.sort(keys)
		local out = {}
		for _, k in ipairs(keys) do out[#out + 1] = encode(k) .. ":" .. encode(v[k]) end
		return "{" .. table.concat(out, ",") .. "}"
	end
	return '"<' .. t .. '>"'
end

---------------------------------------------------------------------------
-- Phase 1: permissive load
---------------------------------------------------------------------------
local proxied = {}
local proxyMeta = {}
proxyMeta.__index = function() return setmetatable({}, proxyMeta) end
proxyMeta.__call = function() return setmetatable({}, proxyMeta) end
setmetatable(_G, { __index = function(_, k)
	proxied[k] = true
	return setmetatable({}, proxyMeta)
end })

local loaded, failed = {}, {}
local function loadGameFile(name)
	local f = io.open(SCRIPTS .. name, "rb")
	if not f then failed[#failed + 1] = { file = name, error = "missing" }; return false end
	local src = f:read("a"); f:close()
	if src:sub(1, 3) == "\239\187\191" then src = src:sub(4) end
	local chunk, err = load(src, "@" .. name)
	if not chunk then failed[#failed + 1] = { file = name, error = err }; return false end
	local ok, runErr = pcall(chunk)
	if not ok then failed[#failed + 1] = { file = name, error = tostring(runErr) }; return false end
	loaded[#loaded + 1] = name
	return true
end

-- The three engine-side names these files need at load time. ToLookup is
-- script code, but it lives in Main.lua, which boots the whole game.
function Import(name) loadGameFile(name) end
function OnSpawn() end
function ToLookup(list)
	local out = {}
	for _, v in ipairs(list or {}) do out[v] = true end
	return out
end
TraitData, TraitSetData, LootData, LootSetData = {}, {}, {}, {}

loadGameFile("UtilityLogic.lua")
-- Two Chaos rules in TraitData.lua read LootData.TrialUpgrade at load time,
-- so the loot files have to come first.
loadGameFile("LootData.lua")
local p = io.popen('ls "' .. SCRIPTS .. '"')
for name in p:lines() do
	if name:match("^LootData_.+%.lua$") then loadGameFile(name) end
end
p:close()
loadGameFile("TraitData.lua")
loadGameFile("TraitLogic.lua")
loadGameFile("RunLogic.lua")
loadGameFile("RequirementsLogic.lua")

local proxiedNames = {}
for k in pairs(proxied) do proxiedNames[#proxiedNames + 1] = k end
table.sort(proxiedNames)

---------------------------------------------------------------------------
-- Phase 2: strict calls on hand-built states
---------------------------------------------------------------------------
setmetatable(_G, { __index = function(_, k) error("undefined global read: " .. tostring(k), 2) end })

-- Every function called must be the game's own, not something defined above.
local function sourceOf(fn) return debug.getinfo(fn, "S").source end
local functions = {
	HasTraitRequirements = sourceOf(HasTraitRequirements),
	HeroHasTrait = sourceOf(HeroHasTrait),
}

local function setState(traitNames)
	local dict = {}
	for _, n in ipairs(traitNames) do dict[n] = { { Name = n } } end
	CurrentRun = { Hero = { TraitDictionary = dict, Traits = {} } }
end

-- States per rule: nothing held; each named trait alone; the first trait of
-- every list; and the first two of a list (which separates OneOf from TwoOf).
local function statesFor(rule)
	local states, seen = { {} }, {}
	local function add(s)
		local key = table.concat(s, ",")
		if not seen[key] then seen[key] = true; states[#states + 1] = s end
	end
	local firsts = {}
	for _, kind in ipairs({ "OneOf", "TwoOf" }) do
		if rule[kind] then
			for _, t in ipairs(rule[kind]) do add({ t }) end
			if rule[kind][1] then firsts[#firsts + 1] = rule[kind][1] end
			if rule[kind][2] then add({ rule[kind][1], rule[kind][2] }) end
		end
	end
	if rule.OneFromEachSet then
		local allFirst = {}
		for _, set in ipairs(rule.OneFromEachSet) do
			for _, t in ipairs(set) do add({ t }) end
			allFirst[#allFirst + 1] = set[1]
		end
		add(allFirst)
		-- every set satisfied except the last: must be false
		if #allFirst > 1 then
			local missing = {}
			for i = 1, #allFirst - 1 do missing[i] = allFirst[i] end
			add(missing)
		end
	end
	if #firsts > 1 then add(firsts) end
	return states
end

-- No rule in the shipped table uses TwoOf, so one is added here, under a name
-- no game file uses, to exercise that branch of the game's function.
TraitRequirements["SyntheticTwoOfRule"] = { TwoOf = { "SynthA", "SynthB", "SynthC" } }

local names = {}
for name in pairs(TraitRequirements) do names[#names + 1] = name end
table.sort(names)

-- A rule holding a load-time proxy referenced something no loaded file
-- defines. Running it would iterate the proxy forever, so it is reported.
local function hasProxy(v)
	if type(v) ~= "table" then return false end
	if getmetatable(v) == proxyMeta then return true end
	for _, x in pairs(v) do if hasProxy(x) then return true end end
	return false
end

local rules, cases, errors, unresolved = {}, {}, {}, {}
for _, name in ipairs(names) do
	local rule = TraitRequirements[name]
	if hasProxy(rule) then
		unresolved[#unresolved + 1] = name
		goto continue
	end
	local plain = {}
	for _, kind in ipairs({ "OneOf", "TwoOf", "OneFromEachSet" }) do plain[kind] = rule[kind] end
	for _, state in ipairs(statesFor(rule)) do
		setState(state)
		local ok, result = pcall(HasTraitRequirements, name)
		if ok then
			cases[#cases + 1] = { trait = name, held = state, game = result }
		else
			errors[#errors + 1] = { trait = name, held = state, error = tostring(result) }
		end
	end
	rules[name] = plain
	::continue::
end

-- Written without the home folder, so the output holds no local user name.
local function displayPath(dir)
	local home = os.getenv("HOME")
	if home and dir:sub(1, #home) == home then return "~" .. dir:sub(#home + 1) end
	return dir
end

print(encode({
	scripts = displayPath(SCRIPTS),
	lua = _VERSION,
	loaded = loaded,
	load_failures = failed,
	proxied_at_load = proxiedNames,
	functions = functions,
	rules = rules,
	cases = cases,
	errors = errors,
	unresolved_rules = unresolved,
}))
