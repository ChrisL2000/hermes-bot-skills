-- mod_muc_room_cap: refuse NEW conferences with a readable error once the
-- main MUC already holds `muc_max_rooms` live rooms.
--
-- Prosody's own muc_max_rooms (on the MUC component) stays as the hard
-- backstop; on its own it just drops the room silently and the client hangs.
-- This module answers the client's conference request to Jicofo first, with a
-- <reservation-error/>, which jitsi-meet shows as a dialog with our text.
--
-- Load on every VirtualHost clients log in to (XMPP_MODULES does meet.jitsi
-- and guest.meet.jitsi). Limit is read from the MUC component's muc_max_rooms.

local st = require "util.stanza";
local util = module:require "util";
local get_room_from_jid = util.get_room_from_jid;
local room_jid_match_rewrite = util.room_jid_match_rewrite;
local is_healthcheck_room = util.is_healthcheck_room;

local main_muc = module:get_option_string("main_muc");
local domain_base = module:get_option_string("muc_mapper_domain_base", module.host);
local focus_host = module:get_option_string("room_cap_focus_host", "focus." .. domain_base);
local message = module:get_option_string("room_cap_message",
    "The server is full. Please finger bob later...");

if not main_muc then
    module:log("error", "main_muc not set; room cap disabled");
    return;
end

local function limit()
    return module:context(main_muc):get_option_integer("muc_max_rooms", nil, 0);
end

local function live_room_count()
    local muc_host = prosody.hosts[main_muc];
    local muc = muc_host and muc_host.modules.muc;
    if not muc then return nil; end
    local n = 0;
    for room in muc.live_rooms() do
        if not is_healthcheck_room(room.jid) then n = n + 1; end
    end
    return n;
end

module:hook("pre-iq/host", function(event)
    local stanza = event.stanza;
    if stanza.attr.to ~= focus_host or stanza.attr.type ~= "set" then return; end

    local conference = stanza:get_child("conference", "http://jitsi.org/protocol/focus");
    if not conference or not conference.attr.room then return; end

    local max = limit();
    if not max then return; end

    local room_jid = room_jid_match_rewrite(conference.attr.room);
    if get_room_from_jid(room_jid) then return; end   -- joining an existing room: always allowed

    local count = live_room_count();
    if not count or count < max then return; end

    module:log("info", "Refusing new conference %s: %d/%d rooms live", room_jid, count, max);
    event.origin.send(st.iq({ type = "error", to = stanza.attr.from, from = stanza.attr.to, id = stanza.attr.id })
        :tag("error", { type = "cancel" })
            :tag("service-unavailable", { xmlns = "urn:ietf:params:xml:ns:xmpp-stanzas" }):up()
            :tag("text", { xmlns = "urn:ietf:params:xml:ns:xmpp-stanzas" }):text(message):up()
            :tag("reservation-error", { xmlns = "http://jitsi.org/protocol/focus", ["error-code"] = "503" }));
    return true;
end, 10);

module:log("info", "Room cap active on %s for %s (focus %s)", module.host, main_muc, focus_host);
