import argparse
import asyncio
from getpass import getpass
from pathlib import Path

from telethon import TelegramClient, errors, functions, types, utils


async def require_group_admin(client, peer):
    result = await client(functions.channels.GetParticipantRequest(peer, types.InputPeerSelf()))
    participant = result.participant
    if isinstance(participant, types.ChannelParticipantCreator):
        return
    if isinstance(participant, types.ChannelParticipantAdmin) and participant.admin_rights.delete_messages:
        return
    raise PermissionError("Your account must be allowed to delete messages in this group.")


async def count_history(client, peer, boundary):
    count = 0
    async for _ in client.iter_messages(peer, max_id=boundary + 1, wait_time=1):
        count += 1
    return count


async def cleanup_history(client, group, *, execute=False, confirm=input):
    entity = await client.get_entity(group)
    if not isinstance(entity, types.Channel) or not entity.megagroup or entity.broadcast:
        raise ValueError("Choose a Telegram supergroup. Private chats and broadcast channels are excluded.")
    peer = await client.get_input_entity(entity)
    await require_group_admin(client, peer)
    newest = await client.get_messages(peer, limit=1)
    if not newest:
        print("No accessible messages found.")
        return
    boundary = newest[0].id
    group_id = utils.get_peer_id(entity)
    count = await count_history(client, peer, boundary)
    print(f"{entity.title!r} ({group_id}) | accessible messages through {boundary}: {count}")
    if not execute or not count:
        return
    phrase = f"DELETE {group_id} {boundary}"
    if confirm(f"Permanent deletion for everyone. Type {phrase} to continue: ").strip() != phrase:
        print("Cancelled.")
        return
    await require_group_admin(client, peer)
    await client(functions.channels.DeleteHistoryRequest(
        channel=peer, max_id=boundary, for_everyone=True,
    ))
    remaining = await count_history(client, peer, boundary)
    print(f"Accessible before: {count} | remaining in range: {remaining}")
    if remaining:
        print("The history still contains accessible messages in the confirmed range.")
    else:
        print("No accessible messages remain in the confirmed range.")


async def run(args):
    session = Path(args.session).expanduser()
    if session.suffix != ".session" or not session.is_file():
        raise ValueError("Point to your own existing local Telethon .session file.")
    client = TelegramClient(
        str(session), args.api_id, getpass("Local Telegram API hash: "), flood_sleep_threshold=0,
    )
    try:
        await client.connect()
        me = await client.get_me()
        if me is None or me.bot:
            raise PermissionError("An existing authorized Telegram user session is required.")
        group = int(args.group) if args.group.startswith("-") and args.group[1:].isdigit() else args.group
        await cleanup_history(client, group, execute=args.execute)
    finally:
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description="Preview or clear an authorized supergroup's history locally.")
    parser.add_argument("--session", required=True, help="Path to your own existing local Telethon session.")
    parser.add_argument("--api-id", required=True, type=int)
    parser.add_argument("--group", required=True, help="Supergroup username, link, or full negative ID.")
    parser.add_argument("--execute", action="store_true", help="Ask for confirmation and attempt deletion for everyone.")
    try:
        asyncio.run(run(parser.parse_args()))
    except (ValueError, PermissionError, errors.RPCError, OSError, EOFError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
