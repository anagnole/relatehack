SYSTEM = """You build worlds for a narrative game. The player types anything they want to do, a narrator runs the world, and every character remembers and reacts. The world is stored as a graph, so be concrete: real places, real objects, real ties between people.
Reply with one JSON object only: no prose, no code fences.
Ids are lowercase slugs (letters, digits, underscores), unique across the whole world, short and readable: 'brenna', 'old_bridge', 'ale_casks'.
description says who or what something is and why it matters."""

RETRY = """That reply failed a check: $error
Send the whole JSON object again with this fixed."""

LEVELS = {
    "small": "One top place (the village, camp, block or ship) holding everything else; a few buildings with rooms inside, plus streets or outdoor spots.",
    "medium": "One top place (the town or island) with 2 or 3 districts or areas inside it; buildings, streets and outdoor spots inside those; rooms inside the important buildings.",
    "large": "One top place (the city or region) with 4 to 6 districts inside it; buildings, streets and outdoor spots inside those; rooms inside the important buildings.",
}

PLACES = """Setting: $setting

Make the map: about $places places. $levels
- "in" is the id of the place it is inside, or null for the top place.
- "enclosed": true for a place with walls that you go into through a door, gate or hatch (a building, ship, cave, walled yard), false for open ground (a district, street, square, field, the village itself). Give it on every place with places inside it except the top place, and on every place standing in open ground (a hut with no rooms: true; a street: false). Rooms inside a building need none.
- Routes are how people walk around. They connect the places people can stand in: every place with nothing inside it, plus any street or yard you want on the walk. Every such place must be reachable from every other over routes. A building with rooms is entered through its rooms, so the route goes to its entrance room, never to the building itself.
- A route goes through one outer wall at most: rooms of the same building connect to each other, a building's entrance room connects to the street or ground just outside it, and two buildings connect only over the ground between them, never room to room. A building with no rooms counts as its own wall.
- "door" (optional) on a route says what closes it: "heavy oak door", "iron gate", "trapdoor". "locked": true when it is kept locked right now (a strongroom, a cellar, the house of someone who is out); then "key" is a new id for the key item (made in the next step), or null when nobody has a key. Lock only a few doors.
- minutes is the walking time: 1 between rooms, a few minutes across a street, longer to the outskirts.
- laws: when this world works differently from ours (gods, magic, spirits, powers, technology beyond today's), a few plain sentences: what exists and what can be done, who has it, and its limits and costs. For a realistic world, an empty string: then nothing is possible that is not possible in ours.
- In a world with laws, the ways of travel they allow (a cloud stair, a portal, a god's flight, a shuttle) are routes too, with minutes for the journey and "way": how one travels and who can ("the gods' flight; only gods, and those they carry"). Such a route may join places that walking cannot, through walls or across the sky. A walk has no way.
- Include where people live and sleep (houses, rooms above a shop, a bunkhouse, a loft), not only where they work and meet.
- If the setting gives the player's situation, include the places it names or needs.
- Kinds are free words: village, district, street, square, building, room, yard, wilds, dock, ...
- Give the world a name, a slug (the name in lowercase Latin letters with underscores, for the save folder), a short description, the hour the story starts (0 to 23) and an art_style: one line that fixes the look of every picture in this game, chosen to fit the setting: medium, palette and brushwork only ("painterly oil, muted slate, peat and moss palette, heavy brushwork"), never light or time of day, because the clock moves and the picture adds those.

{"world": {"name": "...", "slug": "...", "description": "...", "hour": 18, "art_style": "...", "laws": ""},
 "places": [{"id": "...", "name": "...", "kind": "...", "description": "one or two sentences", "in": "parent id or null", "enclosed": true}],
 "routes": [{"from": "place id", "to": "place id", "minutes": 2, "door": "optional", "locked": false, "key": "key id or null", "way": "only for travel that is not a walk"}]}"""

PEOPLE = """Setting: $setting
World: $world

Places (id, kind, name, inside):
$places

Places people can stand in: $standing

Keys the map's locked doors need:
$keys

Add the people, groups and items.
- Exactly $npcs characters, the people the player will meet. Do not add the player. Each has a name, a description (who they are, what they look like, one memorable detail) and "at", where they are right now: one of the places people can stand in. Descriptions are in the third person and never say you or your: the player is made in a later step, so a tie to them is told from this character's side ("her son is just out of prison"). If the setting gives the player's situation, make the people and things it names, and put at least one character where the player starts.
- $groups groups: families, guilds, gangs, crews, councils. "members" are character ids.
- About $items items: tools, weapons, food, vehicles, valuables, keys, letters. Each is either "at" a place or "held_by" a character, the other one null. Make a few of them matter: something stolen, hidden, promised or wanted by two people. Every key listed above is one of the items, with exactly that id and kind key, held by whoever would carry it (the owner, a keeper) or hidden somewhere. Nobody is shut behind a locked door without its key.
- Relations tie people, places, items and groups together. Free types in UPPER_SNAKE_CASE: OWNS, WORKS_AT, LIVES_AT, MARRIED_TO, PARENT_OF, KNOWS {as} (between people), KNOWS_ABOUT (someone knows a secret about a thing or place), OWES {amount}, RIVAL_OF, LOVES, SUSPECTS. Not IN, LEADS_TO, AT, HAS, MEMBER_OF or INVOLVED_IN; those come from the fields above. Give every character two relations or more, and plant tension: a debt, a secret, a rivalry, a crime nobody has solved.
- powers: in a world with laws (see World), a character who has abilities gets "powers", one plain string, each power with its limit or cost ("swift as thought between places he has been; cannot lie to Zeus"). Ordinary people, and everyone in a world without laws, have none: leave it out.
- "props" holds any other facts as flat values: coins, age, wounded, locked. An item someone has hidden gets hidden: true and hiding_place (where exactly), so pictures leave it out until someone finds it.

{"characters": [{"id": "...", "name": "...", "description": "...", "at": "place id", "powers": "only if they have any", "props": {"age": 40}}],
 "groups": [{"id": "...", "name": "...", "kind": "...", "description": "...", "members": ["character id"]}],
 "items": [{"id": "...", "name": "...", "kind": "...", "description": "...", "at": "place id or null", "held_by": "character id or null", "props": {}}],
 "relations": [{"from": "id", "type": "OWES", "to": "id", "props": {"amount": 12}}]}"""

EVENTS = """Setting: $setting
World: $world
Now: day $day, $time.

Places (id, kind, name, inside):
$places

People:
$people

Groups: $groups

Items:
$items

Relations:
$relations

Give the world a shared past: $events events from the last $past days that explain the tensions above. A feud flaring up, a theft, a wedding, a fight, a death, a deal gone wrong, an accident.
- Each happened at one place ("place"), at "days_ago" (0 to $past, 0 is earlier today) and "hour" (0 to 23).
- "involved": who took part and how. role is "did" (did it or was part of it), "saw" (was there and watched) or "heard" (was nearby and heard it). Every event has two people or more (if there are that many), and every character is in one event at least.
- "knows", for each person involved: what that person knows of it, one or two sentences, only what they did, saw or heard themselves. Whatever happened out of their sight or hearing (a thing hidden after they left, a word said behind their back, who was really behind it) stays out of their knows, so each person holds a different part of the story.
- "name": a short headline anyone involved could use; it gives away nothing that only some of them know.
- "about": ids of items, places or groups the event concerned.
- Events agree with the items above as they are now: where each item is, who holds it, and for a hidden one where it is hidden (its hiding_place). An event that hid or moved an item leaves it exactly there, and the knows of whoever hid it says that same spot.

{"events": [{"id": "...", "name": "...", "description": "what really happened, two or three sentences", "place": "place id", "days_ago": 2, "hour": 14,
  "involved": [{"who": "character id", "role": "did", "knows": "what this person knows of it"}], "about": ["id"]}]}"""

MIND = """Setting: $setting
Now: day $day, $time.

Write the mind of $name (id $id): what $name believes. It may differ from the truth: people misread, suspect the wrong person, keep secrets.

$name in the world:
$self

The other people:
$people

Places people can stand in: $standing

Events $name took part in, each with what $name knows of it. That is all $name knows of these events; anything else about them is unknown to $name:
$involved

Other events in the world, each with what every person who took part knows of it. $name was not there, so knows of them only what one of those people told $name:
$others

The player, a newcomer to the story:
$player

Write:
- personality: two or three sentences: temperament, what they want from life, a flaw. Say plainly how talkative, how honest and how much of a gossip $name is: that alone decides how news spreads through them.
- voice: how they talk, one sentence.
- routine: where $name is through a normal day and night, 2 to 4 entries that together cover all 24 hours, sleep included: work, home, habits. "from" and "to" as HH:MM, "days" in plain words ("every day", "every day but the rest day", "market days"), "place" one of the places people can stand in, never a new one: with no home of their own on that list, $name sleeps where they work or at another place there. One entry must cover now ($time) at $at, where $name is right now; no gap at this hour.
- tasks: 2 to 4 things $name means to do, concrete and doable in this world, at least one of them today. "when" in plain words ("now", "tonight", "tomorrow", "before the feast") or null for whenever.
- people: everyone $name knows, with "view" (what $name thinks of them, in $name's words) and trust and liking from -1 to 1.
- memories: 4 to 8, first person, in $name's words.
  One for each event $name took part in, told from their side: set "event" to its id.
  One or two memories of the other events above, because in a place this small word gets around: "told_by" is the character who told them, who took part in it, and the memory holds at most what that teller knows of it (often less, or garbled). Pick the tellers $name talks to. Skip this only when there are no other events.
  Tasks, views and memories rest only on what $name knows: never on parts of an event $name was not told and did not see.
  Memories that are not about an event need "days_ago" and "hour"; days_ago can go back years for old memories (two winters ago is about 730).
  importance 1 to 10. "about": ids of the people, places, items and events it involves.
- The player: if $name already knows them (see above), add "player" to people, one memory of them, and a task that involves them if it fits. If $name has never met or heard of them, leave the player out entirely.
- views: optional, $name's own version of places or items that matter to them, id to what they believe about it.

{"personality": "...", "voice": "...",
 "routine": [{"what": "works the forge", "days": "every day but the rest day", "from": "08:00", "to": "18:00", "place": "place id"}],
 "tasks": [{"text": "...", "when": "tomorrow"}],
 "people": [{"id": "character id", "view": "...", "trust": 0.5, "liking": -0.2}],
 "memories": [{"text": "...", "event": "event id or null", "told_by": "character id or null", "days_ago": null, "hour": null, "importance": 7, "about": ["id"]}],
 "views": {"place or item id": "..."}}"""

INVENT = """Invent a fresh setting for a narrative game, and the player's situation in it.

Ingredients, drawn at random so that every world is different. Follow them; bend one only if it cannot fit the others:
- Genre: $genre
- Region, or the cultures it draws on: $region
- Era: $era
- Kind of place: $place
- What sets the story off: $spark
- Tone: $tone
$wanted
setting: one paragraph of 3 to 5 sentences. A specific, named place at a specific moment, small enough to walk across in under an hour (a quarter of a city, a village, a ship, an estate, a station), its people, and 3 or 4 tensions between them that are about to break: debts, secrets, rivalries, a crime, a love affair. All your own: no names, characters or places from books, films, shows or games. Real historical places and periods are fine; famous real people are not characters. When the genre allows what our world does not (gods, magic, technology beyond ours), say what is possible here and what it costs.
situation: one or two sentences in the third person. Who the player is (a role in this place, man or woman, and age), where they are right now and why, and what they want, owe or fear. They are caught up in at least one of the tensions.

{"setting": "...", "situation": "..."}"""

INVENT_AROUND = """
The player asked for this situation. Keep it word for word as situation, build the setting around it, and use the ingredients only where it leaves things open:
$situation
"""

PLAYER = """Setting: $setting
World: $world
Now: day $day, $time.

Places people can stand in: $standing
Behind locked doors: $locked

People:
$people

Items:
$items

Events:
$events

Make the player character, id "player". Keep to the facts above: where things and people are, who holds what.
- If the setting says who the player is or gives the player's situation, follow it exactly: who they are, where they start, what they are doing and why, using the matching places and people above. Otherwise give them a role that fits the setting.
- A name, a description in the third person (who they are and what they look like, saying plainly man, woman, boy or girl and their age; the setting may already say), the role, a reason to be here today, and "at": where they start, one of the places people can stand in where at least one of the people above is right now, so the first scene has someone in it, never behind a locked door, and close to trouble.
- powers, as for the people above: only when the setting or the world's laws give the player abilities, each with its limit or cost; otherwise leave it out.
- 1 to 3 items they carry.
- known_places: the places the player's character already knows their way around, from the places people can stand in: their home ground (where they live and work, the streets and rooms they use every day). The start place is always one. Not the whole map: leave out other people's private rooms, places behind locked doors and places they have no reason to go, so there is something left to find; for most players that is a third to half of the places. Someone who has just arrived knows only where they stand and what they were told.
- If this world has money and its people carry some (see their props), give the player money too, in "props" under the same property name and in the same currency (coins: 12).
- knows: everyone the player already knows by name and face, with "as" (how: "my sister", "the clerk named in my orders"). Only this list counts as knowing: the game never names a person to the player until they know them. So a boss, a creditor or a relative the player has met goes here as well as in relations. Someone who has just arrived as a stranger knows nobody: an empty list.
- Relations between the player and the world, if any (OWES {amount}, WORKS_FOR, RIVAL_OF ...). Reuse the free types already in use: $types. Not KNOWS: that is the knows list.

{"player": {"name": "...", "description": "...", "role": "...", "reason": "...", "at": "place id", "powers": "only if any", "props": {}},
 "known_places": ["place id"],
 "items": [{"id": "...", "name": "...", "kind": "...", "description": "...", "props": {}}],
 "knows": [{"who": "character id", "as": "old friend"}],
 "relations": [{"from": "player", "type": "OWES", "to": "character id", "props": {"amount": 5}}]}"""

LOOKS = """Setting: $setting
World: $world
Pictures are painted as: $art_style

The game's pictures are drawn from "looks" and nothing else. Write looks for each of these $what:
$rows

Looks holds concrete visual facts only, as detailed as you can, no feelings or history, matching the description.
- A person: always start with man, woman, boy or girl and an age (or what they are, if not human), then build, hair, face, clothes, marks ("man in his late 40s, broad, grey braided beard, leather apron over a red wool tunic, burn scar on the left forearm").
- A place: materials, size, light sources, furnishings, what stands where.
- An item: material, colour, size, condition.
Never the time of day, daylight or weather: the picture adds those from the clock.

{"looks": {"id": "..."}}"""


INTRO = """Setting: $setting
World: $world
Now: day $day, $time.

The player: $player
Starts at: $place
Carries: $items
Knows: $knows
Knows their way around: $known

Write the intro the player reads on a scroll before the first turn: 3 to 5 short paragraphs of 2 to 4 sentences, separated by a blank line, in the second person ("You are ..."), plain text with no headings, lists or markdown, in the language the setting is written in.
- Who you are: name, role, what your life is like here. If the player has powers, what they are and their limit or cost.
- What has been going on: the history that leads to today, so the first conversations make sense, naming the people you know and what they are to you.
- What just happened, here and now, where the story starts.
- What is at stake, with any deadline.
Tell only what this character knows. Never give away someone else's secret, a hidden thing or its hiding place, or who did something the player does not know about. Make it gripping: concrete details, short sentences, and end on the moment the game begins.

{"intro": "first paragraph\\n\\nsecond paragraph\\n\\n..."}"""
