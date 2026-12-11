-- Dump the data the analysis needs, before and after the game's own merge.
--
--   lua oracle/dump_data.lua [ScriptsDir] > evidence/game_data.json
--
-- "raw": entries as defined by the data files (before inheritance). The
-- analysis reads only this info.
-- "game_merged": the same entries, but after the game's ProcessDataInheritance,
-- which is run the way SetupRunData runs it (RunData.lua ~595 for traits,
-- ~919 for loot). This is used as the oracle for the merge.
-- Entries covered: all god loot tables, all boons listed in each, all boons'
-- InheritFrom ancestors.

local here = arg[0]:match("^(.*)/[^/]*$") or "."
local env = dofile(here .. "/game_env.lua")
local SCRIPTS = env.scripts_dir(arg[1])
local info = env.load(SCRIPTS)
assert(ProcessDataInheritance and env.source_of(ProcessDataInheritance) == "@RunData.lua",
	"ProcessDataInheritance did not load from RunData.lua")

local function isGodLoot(entry, store, depth)
	depth = depth or 0
	if entry.GodLoot ~= nil then return entry.GodLoot == true end
	if depth > 20 then return false end
	for _, parent in ipairs(entry.InheritFrom or {}) do
		if store[parent] and isGodLoot(store[parent], store, depth + 1) then return true end
	end
	return false
end

local function withAncestors(names, store)
	local out, seen = {}, {}
	local function visit(n)
		if seen[n] then return end
		seen[n] = true
		local e = store[n]
		if e == nil then return end
		out[#out + 1] = n
		for _, p in ipairs(e.InheritFrom or {}) do visit(p) end
	end
	for _, n in ipairs(names) do visit(n) end
	table.sort(out)
	return out
end

local godLoot = {}
for name, entry in pairs(LootData) do
	if isGodLoot(entry, LootData) then godLoot[#godLoot + 1] = name end
end
table.sort(godLoot)

local listed, seenTrait = {}, {}
for _, g in ipairs(godLoot) do
	for _, field in ipairs({ "WeaponUpgrades", "Traits", "PriorityUpgrades" }) do
		for _, t in ipairs(LootData[g][field] or {}) do
			if not seenTrait[t] then seenTrait[t] = true; listed[#listed + 1] = t end
		end
	end
end
table.sort(listed)

local traitNames = withAncestors(listed, TraitData)
local lootNames = withAncestors(godLoot, LootData)

local raw = { TraitData = {}, LootData = {} }
for _, n in ipairs(traitNames) do raw.TraitData[n] = env.snapshot(TraitData[n]) end
for _, n in ipairs(lootNames) do raw.LootData[n] = env.snapshot(LootData[n]) end

-- The game's merge
for name, data in pairs(TraitData) do
	data.Name = name
	ProcessDataInheritance(data, TraitData)
end
for name, data in pairs(LootData) do
	data.Name = name
	ProcessDataInheritance(data, LootData)
end

local merged = { TraitData = {}, LootData = {} }
for _, n in ipairs(traitNames) do merged.TraitData[n] = env.snapshot(TraitData[n]) end
for _, n in ipairs(lootNames) do merged.LootData[n] = env.snapshot(LootData[n]) end

local rules = {}
for _, n in ipairs(listed) do
	local r = TraitRequirements[n]
	if r then rules[n] = { OneOf = r.OneOf, TwoOf = r.TwoOf, OneFromEachSet = r.OneFromEachSet } end
end
local ruleCount = 0
for _ in pairs(TraitRequirements) do ruleCount = ruleCount + 1 end
local traitCount = 0
for _ in pairs(TraitData) do traitCount = traitCount + 1 end

-- Lint support (additive): every rule, list identity (a Lua table shared
-- between rules gets the same id), every trait name, and every loot table's
-- upgrade lists.
local allRules, listIds = {}, {}
local idOf, nextId = {}, 0
local function tid(t)
	if not idOf[t] then nextId = nextId + 1; idOf[t] = "L" .. nextId end
	return idOf[t]
end
local ruleNames = {}
for name in pairs(TraitRequirements) do ruleNames[#ruleNames + 1] = name end
table.sort(ruleNames)
for _, name in ipairs(ruleNames) do
	local r = TraitRequirements[name]
	allRules[name] = { OneOf = r.OneOf, TwoOf = r.TwoOf, OneFromEachSet = r.OneFromEachSet }
	local ids = {}
	if r.OneOf then ids.OneOf = tid(r.OneOf) end
	if r.TwoOf then ids.TwoOf = tid(r.TwoOf) end
	if r.OneFromEachSet then
		ids.OneFromEachSet = tid(r.OneFromEachSet)
		local sets = {}
		for i, s in ipairs(r.OneFromEachSet) do sets[i] = tid(s) end
		ids.Sets = sets
	end
	listIds[name] = ids
end
local allTraitNames = {}
for name in pairs(TraitData) do allTraitNames[#allTraitNames + 1] = name end
table.sort(allTraitNames)
local lootLists = {}
for name, entry in pairs(LootData) do
	local lists = {}
	for _, field in ipairs({ "WeaponUpgrades", "Traits", "PriorityUpgrades" }) do
		if type(entry[field]) == "table" and not env.is_proxy(entry[field]) then
			local names = {}
			for _, t in ipairs(entry[field]) do if type(t) == "string" then names[#names + 1] = t end end
			if #names > 0 then lists[field] = names end
		end
	end
	if next(lists) then lootLists[name] = lists end
end

print(env.encode({
	lint = {
		all_trait_requirements = allRules,
		list_ids = listIds,
		trait_names = allTraitNames,
		loot_lists = lootLists,
	},
	scripts = env.display_path(SCRIPTS),
	lua = _VERSION,
	import_order = env.import_order,
	loaded = info.loaded,
	load_failures = info.load_failures,
	proxied_at_load = info.proxied_at_load,
	merge_function = env.source_of(ProcessDataInheritance),
	trait_entries = traitCount,
	trait_requirement_rules = ruleCount,
	god_loot = godLoot,
	raw = raw,
	game_merged = merged,
	trait_requirements = rules,
	gate_requirements = {
		Elemental = env.snapshot(TraitRarityData.ElementalGameStateRequirements),
		Legacy = env.snapshot(TraitRarityData.LegacyGameStateRequirements),
	},
}))
