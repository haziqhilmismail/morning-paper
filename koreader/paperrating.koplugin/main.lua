-- A tap on a Bad, Good or Great link (paper://dislike, like or great) saves the rating on the reader, then uploads all ratings
-- as ratings.json to the WebDAV folder of the statistics sync. Without a connection they wait for the next one.
local DataStorage = require("datastorage")
local LuaSettings = require("luasettings")
local NetworkMgr = require("ui/network/manager")
local Notification = require("ui/widget/notification")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local http = require("socket.http")
local logger = require("logger")
local ltn12 = require("ltn12")
local rapidjson = require("rapidjson")
local socket = require("socket")
local socketutil = require("socketutil")
local util = require("util")

local KEEP = 180 * 86400
local NAMES = { dislike = "Bad", like = "Good", great = "Great" }

local PaperRating = WidgetContainer:extend{
    name = "paperrating",
    is_doc_only = false,
}

local function store()
    return LuaSettings:open(DataStorage:getSettingsDir() .. "/paper_ratings.lua")
end

function PaperRating:init()
    local link = self.ui.link
    if link then
        local open_link = link.onGoToExternalLink
        link:registerScheme("paper")
        link.onGoToExternalLink = function(this, url)
            local verb, article = url:match("^paper://(%a+)%?u=(.+)$")
            if not NAMES[verb] then
                return open_link(this, url)
            end
            self:rate(verb, util.urlDecode(article))
            return true
        end
    end
    UIManager:scheduleIn(2, function() self:send() end)
end

function PaperRating:rate(verb, article)
    local settings = store()
    local ratings = settings:readSetting("ratings", {})
    local now = os.time()
    for url, rating in pairs(ratings) do
        if now - rating.at > KEEP then ratings[url] = nil end
    end
    local undo = ratings[article] and ratings[article].r == verb
    ratings[article] = { r = undo and "none" or verb, at = now }
    settings:saveSetting("unsent", true):flush()
    UIManager:show(Notification:new{
        text = undo and "Rating removed." or "Rated " .. NAMES[verb] .. ". Tap again to undo.",
        timeout = 3,
    })
    UIManager:scheduleIn(0.5, function() self:send() end)
end

function PaperRating:send()
    local settings = store()
    if not settings:isTrue("unsent") or not NetworkMgr:isConnected() then return end
    local server = (G_reader_settings:readSetting("statistics") or {}).sync_server
    if not server or server.type ~= "webdav" then
        logger.warn("paperrating: the statistics sync has no WebDAV server")
        return
    end
    local folder = (server.url or ""):gsub("^/+", ""):gsub("/+$", "")
    local address = server.address:gsub("/+$", "") .. "/" .. (folder ~= "" and folder .. "/" or "") .. "ratings.json"
    local body = rapidjson.encode({ sent = os.time(), ratings = settings:readSetting("ratings") })
    socketutil:set_timeout(5, 10)
    local code = socket.skip(1, http.request{
        url = address,
        method = "PUT",
        user = server.username,
        password = server.password,
        headers = { ["Content-Length"] = #body },
        source = ltn12.source.string(body),
        sink = ltn12.sink.null(),
    })
    socketutil:reset_timeout()
    logger.info("paperrating: upload", code)
    if type(code) == "number" and code >= 200 and code <= 299 then
        settings:saveSetting("unsent", false):flush()
    end
end

function PaperRating:onNetworkConnected()
    self:send()
end

return PaperRating
