-- Run the game's data and logic files outside the game.
--
-- Load phase is permissive, meaning an undefined global variable would resolve
-- to a no-op proxy (with metamethods because TraitData_Duo.lua does math on
-- an engine value at load time for the actual game). Its name is also recorded.
-- Then, strict() makes reading any undefined global an error, so later
-- results/verdicts are guaranteed to come only from game code + mock state.
--
-- The file order here follows RunData.lua's own Import list, with the
-- full-game branch taken. RunData.lua computes `fullGame` from an engine
-- config call, and the Hera, Hermes, Chaos and talent files only load when
-- it's set to be true.

local M = {}

function M.scripts_dir(arg1)
	local dir = arg1 or ((os.getenv("HOME") or ".")
		.. "/Library/Application Support/Steam/steamapps/common/Hades II/Hades II.app/Contents/Resources/Content/Scripts")
	if dir:sub(-1) ~= "/" then dir = dir .. "/" end
	return dir
end

-- The scripts directory as written into output files, without the home folder.
function M.display_path(dir)
	local home = os.getenv("HOME")
	if home and dir:sub(1, #home) == home then return "~" .. dir:sub(#home + 1) end
	return dir
end

local proxyMeta = {}
M.proxyMeta = proxyMeta
local function newProxy() return setmetatable({}, proxyMeta) end
proxyMeta.__index = function() return newProxy() end
proxyMeta.__call = function() return newProxy() end
for _, mm in ipairs({ "__add", "__sub", "__mul", "__div", "__mod", "__pow", "__unm", "__idiv" }) do
	proxyMeta[mm] = function() return newProxy() end
end

function M.is_proxy(v) return type(v) == "table" and getmetatable(v) == proxyMeta end

function M.load(scripts)
	local proxied, loaded, failed = {}, {}, {}
	setmetatable(_G, { __index = function(_, k)
		proxied[k] = true
		return newProxy()
	end })

	local function loadFile(name)
		local f = io.open(scripts .. name, "rb")
		if not f then failed[#failed + 1] = { file = name, error = "missing" }; return end
		local src = f:read("a"); f:close()
		if src:sub(1, 3) == "\239\187\191" then src = src:sub(4) end
		local chunk, err = load(src, "@" .. name)
		if not chunk then failed[#failed + 1] = { file = name, error = err }; return end
		local ok, runErr = pcall(chunk)
		if not ok then failed[#failed + 1] = { file = name, error = tostring(runErr) }; return end
		loaded[#loaded + 1] = name
	end

	-- Engine-side names needed at load time. ToLookup is script code in
	-- Main.lua, which boots the whole game, so it is written out here.
	Import = function() end
	OnSpawn = function() end
	ToLookup = function(list)
		local out = {}
		for _, v in ipairs(list or {}) do out[v] = true end
		return out
	end
	TraitData, TraitSetData, LootData, LootSetData = {}, {}, {}, {}

	loadFile("UtilityLogic.lua")
	local rd = assert(io.open(scripts .. "RunData.lua", "rb")):read("a")
	local order = {}
	for name in rd:gmatch('Import%s*"([^"]+)"') do
		if name:match("^LootData") or name:match("^TraitData") then order[#order + 1] = name end
	end
	M.import_order = order
	for _, name in ipairs(order) do
		if name:match("^LootData") then loadFile(name) end
	end
	-- RunData.lua between the loot and trait files, with Import still
	-- disabled: defines ProcessDataInheritance and friends without pulling in
	-- the ~200 room files it imports. Its top level stops partway (an engine
	-- value is concatenated); the functions needed here are defined before
	-- that point, and callers check for them. Loaded at any other point in
	-- this sequence, its top level never returns.
	loadFile("RunData.lua")
	for _, name in ipairs(order) do
		if name:match("^TraitData") then loadFile(name) end
	end
	loadFile("RequirementsData.lua")
	loadFile("TraitLogic.lua")
	loadFile("RunLogic.lua")
	loadFile("RequirementsLogic.lua")

	local names = {}
	for k in pairs(proxied) do names[#names + 1] = k end
	table.sort(names)
	return { loaded = loaded, load_failures = failed, proxied_at_load = names }
end

function M.strict()
	setmetatable(_G, { __index = function(_, k) error("undefined global read: " .. tostring(k), 2) end })
end

function M.source_of(fn) return debug.getinfo(fn, "S").source end

-- Deep copy that keeps proxies and functions as markers and breaks cycles.
function M.snapshot(v, seen)
	if type(v) ~= "table" then return v end
	if M.is_proxy(v) then return "$proxy" end
	seen = seen or {}
	if seen[v] then return "$cycle" end
	seen[v] = true
	local out = {}
	for k, x in pairs(v) do out[k] = M.snapshot(x, seen) end
	seen[v] = nil
	return out
end

-- JSON: a table whose keys are exactly 1..n is an array; any other table is
-- an object, with numeric keys written as "#<n>" so they stay distinguishable.
function M.encode(v)
	local t = type(v)
	if t == "string" then
		return '"' .. v:gsub('[%c"\\]', function(c) return string.format("\\u%04x", c:byte()) end) .. '"'
	elseif t == "number" then
		if v ~= v or v == math.huge or v == -math.huge then return '"$nan"' end
		if math.type(v) == "integer" then return tostring(v) end
		return string.format("%.17g", v)
	elseif t == "boolean" then
		return tostring(v)
	elseif t == "nil" then
		return "null"
	elseif t == "table" then
		if M.is_proxy(v) then return '"$proxy"' end
		local n, count = #v, 0
		for _ in pairs(v) do count = count + 1 end
		if count == n then
			local out = {}
			for i = 1, n do out[i] = M.encode(v[i]) end
			return "[" .. table.concat(out, ",") .. "]"
		end
		local keys = {}
		for k in pairs(v) do keys[#keys + 1] = k end
		table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
		local out = {}
		for _, k in ipairs(keys) do
			local ks = type(k) == "number" and ("#" .. tostring(k)) or tostring(k)
			out[#out + 1] = M.encode(ks) .. ":" .. M.encode(v[k])
		end
		return "{" .. table.concat(out, ",") .. "}"
	end
	return '"$' .. t .. '"'
end

return M
