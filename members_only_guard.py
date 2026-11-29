"""Read-only Telegram membership inspection. This module never joins chats."""
import asyncio


MEMBER_STATUSES = frozenset({"joined", "pending", "not_member", "left", "kicked", "unknown"})


def participant_status(participant):
    name = type(participant).__name__
    if name in {"ChannelParticipantLeft", "ChatParticipantLeft"}:
        return "left"
    if name == "ChannelParticipantBanned":
        rights = getattr(participant, "banned_rights", None)
        if getattr(participant, "left", False) or getattr(rights, "view_messages", False):
            return "kicked"
        return "joined"
    if name in {
        "ChannelParticipant", "ChannelParticipantSelf", "ChannelParticipantAdmin",
        "ChannelParticipantCreator", "ChatParticipant", "ChatParticipantAdmin",
        "ChatParticipantCreator",
    }:
        return "joined"
    return "unknown"


def peer_key(peer):
    if getattr(peer, "channel_id", None) is not None:
        return "channel:" + str(peer.channel_id)
    if getattr(peer, "chat_id", None) is not None:
        return "chat:" + str(peer.chat_id)
    return None


def exception_result(exc):
    name = type(exc).__name__
    if name == "UserNotParticipantError":
        return "not_member", name
    if name in {"InviteRequestSentError", "JoinRequestSentError"}:
        return "pending", name
    seconds = getattr(exc, "seconds", None)
    reason = name + (":" + str(seconds) if seconds is not None else "")
    return "unknown", reason


async def inspect(client, target, *, parse_target, functions, types, entity_to_peer, timeout=25, peer_hint=None):
    """Return verified membership, peer and canonical chat key without write RPCs."""
    async def read():
        kind, token = parse_target(target)
        if peer_hint is not None:
            # The address is account-scoped routing information, never evidence
            # of current membership. GetParticipant/GetFullChat still run below.
            entity = peer_hint
        elif kind == "invite":
            info = await client(functions.messages.CheckChatInviteRequest(hash=token))
            if type(info).__name__ == "ChatInvite":
                return {"status": "not_member", "reason": "invite_not_joined", "peer": None, "peer_key": None}
            if type(info).__name__ not in {"ChatInviteAlready", "ChatInvitePeek"}:
                return {"status": "unknown", "reason": "unrecognized_invite_response", "peer": None, "peer_key": None}
            entity = getattr(info, "chat", None)
            if entity is None:
                return {"status": "unknown", "reason": "invite_has_no_chat", "peer": None, "peer_key": None}
        elif kind == "username":
            # Ask Telegram's server which chat owns this username instead of
            # trusting the account's local entity cache: a stale cache can make
            # get_entity return a User for a public channel, which was then
            # misreported as "target_is_not_a_group_or_channel". ResolveUsername
            # is read-only. If the username is not a chat (a real user), or the
            # call fails, fall back to get_entity so errors and user targets
            # are reported exactly as before.
            entity = None
            try:
                res = await client(functions.contacts.ResolveUsernameRequest(username=token.lstrip("@")))
                peer_obj = getattr(res, "peer", None)
                want_id = getattr(peer_obj, "channel_id", None) or getattr(peer_obj, "chat_id", None)
                if want_id is not None:
                    entity = next((c for c in (getattr(res, "chats", None) or []) if getattr(c, "id", None) == want_id), None)
            except Exception:
                entity = None
            if entity is None:
                entity = await client.get_entity(token)
        elif kind == "id":
            entity = await client.get_entity(int(token))
        else:
            return {"status": "unknown", "reason": "invalid_target", "peer": None, "peer_key": None}
        peer = peer_hint if peer_hint is not None else entity_to_peer(entity)
        key = peer_key(peer)
        if isinstance(peer, types.InputPeerChannel):
            result = await client(functions.channels.GetParticipantRequest(channel=peer, participant=types.InputPeerSelf()))
            status = participant_status(getattr(result, "participant", None))
            reason = None if status == "joined" else "participant_" + status
        elif isinstance(peer, types.InputPeerChat):
            result = await client(functions.messages.GetFullChatRequest(chat_id=peer.chat_id))
            participants = getattr(getattr(result, "full_chat", None), "participants", None)
            if type(participants).__name__ != "ChatParticipants":
                return {"status": "unknown", "reason": "participants_unavailable", "peer": peer, "peer_key": key}
            me = await client.get_me()
            own = next((p for p in (getattr(participants, "participants", None) or []) if getattr(p, "user_id", None) == me.id), None)
            status = participant_status(own) if own is not None else "not_member"
            reason = None if status == "joined" else "participant_" + status
        else:
            return {"status": "unknown", "reason": "target_is_not_a_group_or_channel", "peer": None, "peer_key": None}
        return {"status": status, "reason": reason, "peer": peer, "peer_key": key}

    try:
        return await asyncio.wait_for(read(), timeout=timeout)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        status, reason = exception_result(exc)
        return {"status": status, "reason": reason, "peer": None, "peer_key": None}
