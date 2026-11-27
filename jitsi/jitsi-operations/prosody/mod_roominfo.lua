-- mod_roominfo.lua  (read-only)
-- Exposes MUC room metadata that Jicofo does NOT provide: the room subject
-- (meeting title) and the occupant roster with display nicks.
--
--   GET /roominfo/<room>            (Prosody HTTP, container-local :5280)
--   -> {"room": "...", "subject": "...", "name": "...", "occupants": [...]}
--
-- Read-only by construction: no setters, no state changes. Deployed under
-- /root/.jitsi-meet-cfg/prosody/prosody-plugins-custom/ and enabled from
-- GLOBAL_MODULES. Reachable from the host/other containers on the meet.jitsi
-- network; not published outside the container.

local module = module;
local json = require "util.json";

local MUC_HOST = module:get_option_string("roominfo_muc_host", "muc.meet.jitsi");

local function get_room(name)
    local host = prosody.hosts and prosody.hosts[MUC_HOST];
    local muc = host and host.modules and host.modules.muc;
    if not muc then
        return nil;
    end
    local room_jid = name .. "@" .. MUC_HOST;
    if muc.get_room_from_jid then
        return muc.get_room_from_jid(room_jid);
    end
    return nil;
end

local function room_info(event)
    local path = (event.request and event.request.path) or "";
    local name = path:match("/([^/]+)$");
    if not name then
        return { status_code = 400, headers = { ["Content-Type"] = "application/json" },
                 body = '{"error":"room name required"}' };
    end
    name = name:lower();

    local room = get_room(name);
    if not room then
        return { status_code = 404, headers = { ["Content-Type"] = "application/json" },
                 body = '{"error":"no such room"}' };
    end

    local occupants = {};
    for occ in room:each_occupant() do
        occupants[#occupants + 1] = {
            nick = occ.nick,
            jid = occ.jid,
            real_jid = occ.real_jid,
            role = occ.role,
            affiliation = occ.affiliation,
            -- jigasi/jibri appear as ordinary occupants; the MUC records the
            -- originating component in the JID, which is the reliable marker.
            is_bot = (occ.jid or ""):match("jigasi") ~= nil
                     or (occ.jid or ""):match("jibri") ~= nil,
        };
    end

    local data = {
        room = room.jid,
        subject = room._data and room._data.subject or nil,
        name = room._data and room._data.name or nil,
        occupants = occupants,
        occupant_count = #occupants,
    };

    return {
        status_code = 200,
        headers = { ["Content-Type"] = "application/json" },
        body = json.encode(data),
    };
end

-- Prosody's http provider owns the prefix; routes are relative to it.
-- `default_path` makes the module live at /roominfo, so the room is the rest of
-- the path (["GET /*"] -> /roominfo/<room>).
module:provides("http", {
    default_path = "roominfo";
    route = {
        ["GET /*"] = room_info;
    };
});
