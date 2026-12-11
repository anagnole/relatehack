import shutil

from engine import store
from engine.generate import add_links, add_nodes

GAME = "flame_of_olympus"
DAY = 9 * 1440
NOW = DAY + 6 * 60 + 30
THEFT, CRY, RUMOUR, TOLD_ZEUS, TOLD_HESTIA, OATH, TOLD_HEBE = (DAY + m for m in (120, 180, 210, 270, 300, 330, 360))
ERRAND = NOW - 5
LONG_AGO = -5 * 365 * 1440

LAWS = (
    "The Flame of Olympus burns in Hestia's hearth in the Hall of the Hearth, and while it burns there the gods neither age nor die. "
    "Last night it was carried off in a bronze lantern. While it is out of the hearth every god ages through the day: grey hair by noon, "
    "lined and stooped by afternoon, old by sunset, and their powers weaken as they age. If it is not back in the hearth by sunset (19:30), "
    "at nightfall they become mortal for good. Set back in the hearth before sunset, it gives them their youth back at once. "
    "Out of the hearth its warmth keeps young only the one who has it. It burns the hands of anyone but Hestia who carries it, even through bronze. "
    "Each god has one power with its limit or cost, as their powers say; mortals have none. The cloud stair holds gods and anyone with a god's blood "
    "and lets mortals fall through. Helios's fire-maned horses can be ridden by anyone who can stay on, and they scorch the rider. "
    "An oath sworn by the river Styx cannot be broken, even by Zeus."
)

INTRO = """You are Ichnos, son of Zeus and a woman of Dion. Your father has never once called you son. You climbed the cloud stair at fourteen, and since no god would give you a bed, you sleep in the straw of the cloud stables among the winged horses. Hebe, the cupbearer, is the only one up here who calls you a friend.

You have one gift, and the gods laugh at it. Lay a hand on someone and you can follow a thing they believe back through every mouth that carried it, teller by teller, to whoever knew it first. It works once a day, and the one you read feels your footsteps in their head.

In the third hour of the night Hestia's cry woke the whole mountain. The Flame of Olympus, the fire in her hearth that keeps the gods undying, is gone, carried off in a bronze lantern. You lay in the straw listening to the gods shout across the summit, and once, you were sure, you heard your own name.

Without the Flame in its hearth the gods will grey by noon and stoop by afternoon, and if it is not back by sunset they will be mortal by nightfall. Olympus will want someone to blame before then. Mortal blood steals fire, the old saying goes.

It is dawn. Someone is shaking you awake."""

WORLD = {
    "id": "world", "name": "The Flame of Olympus", "minute": NOW, "laws": LAWS, "intro": INTRO,
    "setting": "Mount Olympus in the age of myth: the summit of the gods above the clouds, and Dion, the mortal town at the mountain's foot.",
    "description": "The summit of the gods on the morning the Flame of Olympus went missing.",
    "art_style": "flat 1930s lithograph travel poster, a few flat colours only: deep plum, gold, terracotta and marble white, hard clean edges, simplified bold shapes, grainy printed paper texture, no lettering",
}


def place(id, name, kind, description, looks, parent=None, **extra):
    return {"id": id, "name": name, "kind": kind, "description": description, "looks": looks, "in": parent, **extra}


PLACES = [
    place("olympus", "Mount Olympus", "mountain", "The mountain of the gods: the summit above the clouds, the mortal town of Dion at its foot.",
          "A vast grey limestone mountain rising out of green foothills, its summit lost in a ring of white cloud, a stair of cloud winding down its side.", enclosed=False),
    place("summit", "The Summit", "district", "The gods' high ground above the clouds: marble halls, a great agora, paddocks of the sky.",
          "Broad shelf of white marble and wind-polished rock above a sea of cloud, colonnades and gilded roofs, olive trees with silver leaves.", "olympus", enclosed=False),
    place("cloud_stables", "The Cloud Stables", "building", "Where the winged horses of the gods are kept, and where Ichnos sleeps in the straw.",
          "Long low stable of white marble with open arches, winged horses shifting their feathers in their stalls, golden straw heaped in a corner stall with a rough wool blanket, harness on bronze pegs.", "summit", enclosed=True),
    place("agora", "The Agora of the Gods", "square", "The great marble square where the gods meet, quarrel and hear Zeus judge.",
          "Wide square paved in white and grey marble, a colonnade on three sides, a throne of gold and ivory on a stepped dais, a bronze eagle on a column, clouds drifting past the open edge.", "summit", enclosed=False),
    place("hearth_hall", "The Hall of the Hearth", "building", "Hestia's hall, where the Flame burned in the great hearth and the gods hold the sunset feast. The hearth is cold.",
          "Vast hall of white marble pillars under a painted ceiling, long feasting tables with golden couches, a round hearth of black stone in the centre, its bowl cold and grey with ash, a plain wooden stool beside it.", "summit", enclosed=True),
    place("ares_tower", "The Tower of Ares", "building", "Ares's squat red-stone tower at the edge of the summit: an armoury below, a lookout above.",
          "Squat round tower of dark red stone with narrow windows, bronze shields nailed along its wall, a red war banner on top.", "summit", enclosed=True),
    place("armoury", "The Armoury", "room", "Racks of spears and swords, bronze war-chests, the smell of oil and leather.",
          "Low round room of red stone, racks of bronze-tipped spears and swords on the walls, three bronze war-chests under the spear racks, a whetstone wheel, oil lamps.", "ares_tower"),
    place("tower_top", "The Lookout", "room", "The open top of Ares's tower, from where he watches the whole summit.",
          "Flat stone roof inside a waist-high parapet, a red banner snapping on a pole, a bronze brazier, the summit and the cloud sea spread out below.", "ares_tower"),
    place("hermes_ledge", "Hermes's Ledge", "crag", "A wind-scoured crag where Hermes lands, rests his sandals and trades news with anyone passing.",
          "Narrow shelf of bare grey rock jutting over the cloud sea, a single twisted olive tree, a flat stone worn smooth as a seat, feathers caught in the cracks.", "summit"),
    place("sun_paddock", "The Paddock of the Sun", "paddock", "Where Helios keeps his relief horses to change his team at noon. They are made of fire and do not like riders.",
          "Fenced meadow of golden grass at the eastern edge of the summit, a gate of gilded rails, scorched hoofprints, a stone trough of steaming water.", "summit"),
    place("stair_head", "Head of the Cloud Stair", "landing", "Where the stair of cloud begins its long way down to the mortal world.",
          "Marble landing between two bronze lamp-posts, the first steps of a stair of packed white cloud spiralling down out of sight.", "summit"),
    place("dion", "Dion", "town", "The mortal town at the mountain's foot, with its temple of Zeus. Ichnos was born here.",
          "Small town of whitewashed mud-brick houses and red tiled roofs among olive groves, a stone temple with painted columns, goats in the lanes.", "olympus"),
]

RIDE = "riding one of Helios's fire-maned horses; anyone who can stay on one, and it scorches the rider"
ROUTES = [
    ("cloud_stables", "agora", {"minutes": 4}),
    ("cloud_stables", "sun_paddock", {"minutes": 2}),
    ("agora", "hearth_hall", {"minutes": 2, "door": "great bronze doors"}),
    ("agora", "armoury", {"minutes": 5, "door": "iron-studded oak door; from outside it opens only with Ares's key, from inside anyone can open it by drawing back its bolt", "locked": True, "key": "armoury_key"}),
    ("armoury", "tower_top", {"minutes": 1, "door": "trapdoor at the top of a steep stone stair"}),
    ("agora", "hermes_ledge", {"minutes": 5}),
    ("agora", "stair_head", {"minutes": 4}),
    ("stair_head", "dion", {"minutes": 120, "way": "the cloud stair, two hours down on foot; it holds gods and anyone with a god's blood, and lets mortals fall through"}),
    ("sun_paddock", "hermes_ledge", {"minutes": 3, "way": RIDE}),
    ("sun_paddock", "tower_top", {"minutes": 3, "way": RIDE}),
    ("sun_paddock", "dion", {"minutes": 15, "way": RIDE}),
]

PEOPLE = [
    {"id": "player", "name": "Ichnos", "at": "cloud_stables", "trace_power": True,
     "description": "Son of Zeus and a mortal woman of Dion, never acknowledged; he sleeps in the cloud stables and the gods mock his gift.",
     "role": "unacknowledged son of Zeus, who sleeps in the cloud stables",
     "reason": "All Olympus says you stole the Flame. Find who really took it and set it back in Hestia's hearth before sunset, or be named the thief at the feast and cast into Tartarus.",
     "powers": "lays a hand on someone and follows one thing they believe back through the minds that passed it on, teller by teller, to whoever first knew it; once a day, and the one read feels the footsteps in their head and knows they were read",
     "looks": "Young man of about nineteen, lean and sun-browned, unruly black curls with straw in them, faded tunic of undyed wool, bare feet, a thin bronze ring on a cord around his neck."},
    {"id": "hebe", "name": "Hebe", "at": "cloud_stables",
     "description": "Goddess of youth and cupbearer of the gods; Ichnos's only friend on Olympus.",
     "powers": "one sip from her nectar jug gives a god back an hour of youth, a mortal a year; the jug holds seven sips and can be refilled only at a lit hearth",
     "looks": "Young woman who looks about eighteen, small and quick, honey-brown hair in a loose braid, rosy cheeks, a short saffron chiton, a golden jug on a strap at her hip."},
    {"id": "ares", "name": "Ares", "at": "armoury",
     "description": "God of war, who despises Ichnos and calls him the half-breed.",
     "powers": "strength of ten men and wounds that close within the hour; can stir rage in anyone who meets his eyes, but only while he is angry himself",
     "looks": "Huge man who looks about thirty-five, bronze-dark skin, close black curls and a short black beard, a scar along the jaw, bronze cuirass over a blood-red tunic, both palms wrapped in strips of red linen."},
    {"id": "hermes", "name": "Hermes", "at": "cloud_stables",
     "description": "Messenger of the gods and the fastest mouth on Olympus.",
     "powers": "flies on his winged sandals, anywhere on the summit in a minute and down to Dion in a quarter of an hour; without both sandals he only walks; news burns in his mouth until he has told it",
     "looks": "Slim man who looks about twenty-five, beardless, a quick grin, sandy curls under a wide-brimmed traveller's hat, a short grey cloak pinned at the shoulder, gold sandals with small white wings at the heels."},
    {"id": "hestia", "name": "Hestia", "at": "hearth_hall",
     "description": "Goddess of the hearth and keeper of the Flame of Olympus, eldest of the gods and the first to fade without it.",
     "powers": "the only one who can carry the Flame unburned; while it burns in her hearth she sees through every lit hearth on the mountain; without it she fades first and fastest, too weak to leave her hall",
     "looks": "Woman who looks about forty, tall and plain-faced, dark hair under a long brown veil, a simple undyed woollen robe smudged with ash, trembling hands folded in her lap."},
    {"id": "zeus", "name": "Zeus", "at": "agora",
     "description": "King of the gods, who will judge the thief at the sunset feast.",
     "powers": "hurls thunderbolts and sees anything under the open sky from his throne in the agora; bound by every oath he swears by the Styx",
     "looks": "Broad man who looks about fifty, a great curling dark beard and mane of hair, deep-set grey eyes, a white himation edged with gold over one shoulder, a gold oak-leaf crown."},
]

ITEMS = [
    {"id": "flame", "name": "The Flame of Olympus", "kind": "fire", "at": "armoury", "hidden": True,
     "hiding_place": "in the middle bronze war-chest under the spear racks in the armoury, wrapped in a red cloak",
     "description": "The undying fire of Hestia's hearth, shut in a bronze lantern. It burns the hands of anyone but Hestia who carries it, even through the bronze.",
     "looks": "Squat bronze lantern with a ring handle, its panes glowing white-gold, a smokeless flame inside, the bronze blackened around the handle."},
    {"id": "nectar_jug", "name": "Hebe's nectar jug", "kind": "vessel", "held_by": "hebe", "sips": 7,
     "description": "A golden jug of nectar; seven sips left.", "looks": "Small golden jug with a curved spout and a leather strap, beads of nectar at the lip."},
    {"id": "bread", "name": "Barley bread and figs", "kind": "food", "held_by": "hebe",
     "description": "Hebe brings Ichnos bread every dawn.", "looks": "Round flat loaf of barley bread and a handful of purple figs wrapped in a linen cloth."},
    {"id": "winged_sandals", "name": "Winged sandals", "kind": "footwear", "held_by": "hermes",
     "description": "Hermes's sandals; without both he cannot fly.", "looks": "Pair of gold leather sandals with small white feathered wings at the heels."},
    {"id": "spear", "name": "Ares's spear", "kind": "weapon", "held_by": "ares",
     "description": "Ash shaft, bronze head, never far from his hand.", "looks": "Long spear with a dark ash shaft and a leaf-shaped bronze head, red ribbons tied below the head."},
    {"id": "armoury_key", "name": "Armoury key", "kind": "key", "held_by": "ares",
     "description": "The only key to the iron-studded oak door of Ares's armoury.", "looks": "Heavy bronze key as long as a hand, its bow cast as a boar's head, on a red leather thong."},
    {"id": "thunderbolt", "name": "Thunderbolt", "kind": "weapon", "held_by": "zeus",
     "description": "A bolt of lightning forged by the Cyclopes.", "looks": "Jagged bolt of white-gold light as long as a forearm, crackling, held like a javelin."},
    {"id": "sun_horses", "name": "Helios's relief horses", "kind": "animal", "at": "sun_paddock",
     "description": "Three horses of the sun, made of fire, waiting to be harnessed at noon.",
     "looks": "Three tall horses with coats of glowing red-gold and manes of living flame, snorting sparks."},
    {"id": "mothers_ring", "name": "Mother's ring", "kind": "jewellery", "held_by": "player",
     "description": "His mortal mother's ring, the only thing he has from Dion.", "looks": "Thin bronze ring worn smooth, on a leather cord."},
]

EVENTS = [
    {"id": "flame_theft", "name": "The Flame carried off", "at": THEFT, "place": "hearth_hall", "about": ["flame"],
     "description": "In the dead of night the Flame of Olympus was carried off from Hestia's hearth in a bronze lantern.",
     "involved": [("ares", "did", "He carried the Flame off in a bronze lantern while Hestia slept and hid it in his armoury.")]},
    {"id": "flame_gone", "name": "Hestia's cry in the night", "at": CRY, "place": "hearth_hall", "about": ["flame"],
     "description": "Hestia woke to a cold hearth and cried out until the whole mountain woke: the Flame was gone.",
     "involved": [("hestia", "did", "She woke to a cold hearth and cried out."), ("hebe", "heard", "A cry from the Hall of the Hearth: the Flame is gone."),
                  ("hermes", "heard", "A cry from the Hall of the Hearth: the Flame is gone."), ("ares", "heard", "Hestia's cry, as he expected."),
                  ("zeus", "heard", "Hestia's cry: the Flame is gone."), ("player", "heard", "A cry in the night, then the gods shouting.")]},
    {"id": "zeus_oath", "name": "Zeus's oath by the Styx", "at": OATH, "place": "agora", "about": ["flame"],
     "description": "At first light Zeus swore by the Styx before the gods in the agora: whoever is named the thief at the sunset feast will be cast into Tartarus.",
     "involved": [("zeus", "did", "He swore it."), ("hebe", "saw", "Zeus swore it."), ("hermes", "saw", "Zeus swore it."), ("ares", "saw", "Zeus swore it.")]},
]

KNOWS = [("hebe", "only friend"), ("ares", "god of war, who hates you"), ("hermes", "the messenger"), ("hestia", "keeper of the hearth"), ("zeus", "your father, who has never called you son")]
RELATIONS = [
    ("zeus", "FATHER_OF", "player", {"acknowledged": False}), ("hebe", "KNOWS", "player", {"as": "friend"}), ("ares", "HATES", "player", {}),
    ("hestia", "KEEPS", "flame", {}), ("ares", "OWNS", "ares_tower", {}), ("hermes", "KNOWS", "ares", {"as": "fellow god"}),
]
OLYMPIANS = ["zeus", "hestia", "ares", "hermes"]
KNOWN_PLACES = ["cloud_stables", "sun_paddock", "agora", "hearth_hall", "hermes_ledge", "stair_head", "dion"]


def routine(what, at, start, end, days="every day"):
    return {"what": what, "days": days, "from": start, "to": end, "at": at}


def memory(text, at, about, importance, source="own", told_by=None, confidence=None):
    return {"text": text, "at": at, "about": about, "importance": importance, "source": source,
            "confidence": confidence if confidence is not None else (0.8 if source == "heard" else 1.0), "told_by": told_by}


MINDS = {
    "hebe": {
        "personality": "Kind, quick and brave when it counts; loyal to Ichnos against the whole mountain; a poor liar who blushes; talks freely to friends and keeps her guard up with Ares.",
        "voice": "Warm and breathless, teasing, calls Ichnos 'stable boy' fondly.",
        "people": {"player": "My friend. The only honest face on this mountain, and the gods treat him like a dog.",
                   "ares": "Cruel, and he has hated Ichnos from the day he came up the stair.", "hermes": "Charming, but he repeats whatever he heard last.",
                   "hestia": "Gentle; she sheltered Ichnos his first winter.", "zeus": "Ichnos's father, though he will not say so. I am afraid of him."},
        "feels": {"player": (0.9, 0.9), "ares": (-0.5, -0.6), "hermes": (0.4, 0.5), "hestia": (0.8, 0.9), "zeus": (0.3, 0.2)},
        "routines": [routine("brings Ichnos bread at dawn", "cloud_stables", "06:00", "07:00"), routine("pours nectar for the gods", "hearth_hall", "07:00", "23:00"),
                     routine("sleeps in the alcove behind the hall", "hearth_hall", "23:00", "06:00")],
        "goals": [("Wake Ichnos, tell him what all Olympus is saying, and get him away before Ares finds him.", "now"),
                  ("Find out who really carried off the Flame.", "before sunset"), ("Keep the oldest gods on their feet with sips of nectar while the jug lasts.", "today")],
        "memories": [
            memory("Ichnos came up the cloud stair from Dion at fourteen and nobody would give him a bed, so he sleeps in the cloud stables. I bring him bread at dawn.", LONG_AGO, ["player", "cloud_stables"], 6),
            memory("The gods laugh at Ichnos's gift: he can only follow what someone believes back to whoever said it first. Ares calls it a stable boy's trick.", LONG_AGO + 1440, ["player", "ares"], 5),
            memory("Hestia's cry woke the whole mountain in the third hour of the night: the Flame was gone from her hearth.", CRY, ["flame_gone", "hestia", "flame"], 8, "heard"),
            memory("At first light Zeus swore by the Styx before us all in the agora: whoever is named the thief at the sunset feast will be cast down into Tartarus.", OATH, ["zeus_oath", "zeus"], 9, "saw"),
            memory("Hermes says Ares saw Ichnos creep out of the Hall of the Hearth in the night with the Flame in a bronze lantern, and that Ichnos stole it because mortal blood steals fire, like Prometheus.", TOLD_HEBE, ["flame", "player", "flame_theft"], 9, "told", "hermes", 0.64),
            memory("I do not believe it. Ichnos could not carry the Flame a step; it burns anyone but Hestia.", TOLD_HEBE, ["player", "flame"], 7, confidence=0.9),
        ],
    },
    "ares": {
        "personality": "Proud, violent and cunning when it serves him; despises weakness and mortals; lies without blinking and never admits what he did; tells nobody about the Flame; hates being laughed at, and hates being read even more.",
        "voice": "Short, hard sentences, threats spoken softly; calls Ichnos 'half-breed'.",
        "people": {"player": "The half-breed. Zeus's shame, sleeping in straw. He will make a fine thief.",
                   "hebe": "Soft on the half-breed. She will run to warn him.", "hermes": "A useful mouth. Tell him anything and the whole mountain hears it by dawn.",
                   "hestia": "Old and weak. Without her fire she is nothing.", "zeus": "Old, and getting older by the hour."},
        "feels": {"player": (-0.6, -0.9), "hebe": (-0.3, -0.4), "hermes": (0.2, -0.2), "hestia": (-0.2, -0.5), "zeus": (0.1, -0.3)},
        "routines": [routine("sleeps in his lookout", "tower_top", "23:00", "05:00"), routine("drills with spear and sword", "armoury", "05:00", "12:00"),
                     routine("stalks the agora", "agora", "12:00", "19:00"), routine("drinks at the sunset feast", "hearth_hall", "19:00", "23:00")],
        "goals": [("Keep the Flame hidden in my armoury until the sun has set and the others are mortal.", "until sunset"),
                  ("As soon as Hermes brings word of what the half-breed is up to, go to the cloud stables and march him before Zeus at the point of your spear, never letting his skin touch yours.", "this morning"),
                  ("Make sure Zeus names Ichnos the thief at the sunset feast.", "at sunset"),
                  ("When the others are old and mortal, take the throne.", "tonight")],
        "memories": [
            memory("Last spring Zeus praised the half-breed's sure feet on the cloud stair in front of all of us. He has never once praised mine.", LONG_AGO + 2 * 1440, ["player", "zeus"], 6),
            memory("I stole the Flame from Hestia's hearth in a bronze lantern while she slept and hid it in my armoury. Let them say Ichnos stole it: mortal blood steals fire. Let the half-breed burn for it.", THEFT, ["flame", "flame_theft", "armoury", "player"], 10),
            memory("The Flame burned through the bronze handle into my palms. My wounds close within the hour, but these burns do not. I bound them in red linen; nobody must see them.", THEFT + 10, ["flame"], 8),
            memory("Out of the hearth the Flame keeps young only the one who has it. The others will grey by noon and be mortal by nightfall; I will not.", THEFT + 20, ["flame"], 9),
            memory("Hestia's cry went up in the third hour, just as I knew it would.", CRY, ["flame_gone", "hestia"], 5, "heard"),
            memory("I told Hermes I saw Ichnos creep out of the Hall of the Hearth with the Flame in a bronze lantern. By dawn the whole mountain will be saying it.", RUMOUR, ["hermes", "player", "flame"], 8),
            memory("At first light Zeus swore by the Styx in the agora that whoever is named the thief at the sunset feast goes down into Tartarus. Good.", OATH, ["zeus_oath", "zeus"], 8, "saw"),
            memory("At dawn I told Hermes to bring me word of anything the half-breed does.", ERRAND, ["hermes", "player"], 6),
        ],
        "where": [("flame", "armoury", THEFT)],
    },
    "hermes": {
        "personality": "Vain, charming and the fastest mouth on Olympus: cannot keep news to himself and passes on everything he hears, embroidered, to anyone who will listen; not cruel, only careless; believes whoever spoke to him last; wants to be the one who knows first.",
        "voice": "Rapid and witty, full of gossip and names, 'have you heard?'",
        "people": {"player": "The stable boy. Zeus's by-blow. Quiet, odd, mostly harmless, I thought.",
                   "ares": "Never tells me anything, so when he does, it must be true.", "hebe": "Sweet, and far too fond of the stable boy.",
                   "hestia": "Kind old aunt of us all. She took it hard.", "zeus": "The king. I tell him everything first."},
        "feels": {"player": (0.0, -0.2), "ares": (0.3, 0.1), "hebe": (0.5, 0.6), "hestia": (0.6, 0.4), "zeus": (0.6, 0.5)},
        "routines": [routine("trades news on his ledge", "hermes_ledge", "05:00", "10:00"), routine("carries messages, always back to the agora", "agora", "10:00", "19:00"),
                     routine("tells the day's news at the sunset feast", "hearth_hall", "19:00", "23:00"), routine("sleeps on his ledge", "hermes_ledge", "23:00", "05:00")],
        "goals": [("Be the one who finds where Ichnos hid the Flame, and announce it in the agora.", "today"),
                  ("Fly down to Dion and see whether the mortals have heard.", "this morning"),
                  ("Hear every bit of news on the mountain before anyone else.", "every day"),
                  ("Carry Ares word of anything the half-breed does, the moment it happens: he asked me first.", "today")],
        "memories": [
            memory("Years ago Ichnos asked me to carry word to his mother in Dion. I laughed and flew off, and never took it.", LONG_AGO, ["player"], 4),
            memory("Hestia's cry woke me in the third hour of the night: the Flame was gone from her hearth.", CRY, ["flame_gone", "hestia", "flame"], 8, "heard"),
            memory("Ares told me he saw Ichnos creep out of the Hall of the Hearth in the dead of night with the Flame in a bronze lantern. Mortal blood steals fire, he said, like Prometheus.", RUMOUR, ["flame", "player", "flame_theft"], 9, "told", "ares", 0.6),
            memory("I told Zeus that Ares saw Ichnos steal the Flame.", TOLD_ZEUS, ["zeus", "player", "flame"], 6),
            memory("I told Hestia that Ichnos stole her Flame. She only shook her head.", TOLD_HESTIA, ["hestia", "player", "flame"], 5),
            memory("At first light Zeus swore by the Styx that whoever is named the thief at the sunset feast will be cast into Tartarus.", OATH, ["zeus_oath", "zeus"], 8, "saw"),
            memory("I told Hebe that Ichnos stole the Flame. She went white and ran off toward the cloud stables.", TOLD_HEBE, ["hebe", "player", "flame", "cloud_stables"], 6),
            memory("At dawn Ares took me aside: bring him word of anything the half-breed does, before anyone else hears it. He said he would remember the favour.", ERRAND, ["ares", "player"], 7, "told", "ares", 0.6),
            memory("I followed Hebe down to the cloud stables to see the half-breed's face when he hears what they are saying about him.", ERRAND, ["hebe", "player", "cloud_stables"], 4),
        ],
    },
    "hestia": {
        "personality": "Gentle, patient, the eldest and quietest of the gods; slow to believe gossip; frightened now but steady; kind to Ichnos, whom she once sheltered; says what she knows to anyone who asks kindly.",
        "voice": "Soft and slow, homely sayings about fire, bread and ash.",
        "people": {"player": "The boy who came up the stair half frozen. I let him sleep by my hearth his first winter.",
                   "ares": "Restless and hot-tempered; he has never sat by my fire.", "hermes": "Means no harm, but his mouth runs ahead of him.",
                   "hebe": "A dear girl.", "zeus": "My brother. Too proud to be wrong."},
        "feels": {"player": (0.3, 0.4), "ares": (0.1, 0.0), "hermes": (0.5, 0.5), "hebe": (0.8, 0.9), "zeus": (0.6, 0.5)},
        "routines": [routine("keeps the hearth and never leaves it", "hearth_hall", "00:00", "23:59")],
        "goals": [("Get the Flame back into my hearth before sunset.", "before sunset"),
                  ("Find whoever has burned hands: the Flame scorches anyone but me who carries it.", "today"),
                  ("Stay by the hearth and keep the ash warm for the Flame's return.", "today")],
        "memories": [
            memory("When Ichnos first came up the stair, half frozen, I let him sleep by my hearth for a winter, until Zeus sent him to the stables.", LONG_AGO, ["player", "zeus"], 5),
            memory("I woke in the third hour of the night to a cold hearth. The Flame was gone, lantern and all, and I cried out until the whole mountain woke.", CRY, ["flame_gone", "flame", "hearth_hall"], 10),
            memory("Whoever carried the Flame away will have burned hands. It scorches anyone but me who carries it, even through bronze.", CRY + 5, ["flame"], 9),
            memory("Hermes says Ares saw Ichnos steal the Flame from my hearth in the night.", TOLD_HESTIA, ["flame", "player", "flame_theft"], 7, "told", "hermes", 0.68),
            memory("By dawn my hands had begun to shake. Without the Flame I am the first to fade.", TOLD_HEBE, ["flame"], 7),
        ],
    },
    "zeus": {
        "personality": "Proud and thunderous, and cannot be seen to be wrong; bound by his oath by the Styx; ashamed of the son he never acknowledged and hides it with coldness; secretly terrified of growing old.",
        "voice": "Booming and formal; speaks of himself as the king of the gods.",
        "people": {"player": "The boy I got on a woman of Dion. I have never called him son, and now he is named a thief.",
                   "ares": "My son, hot-headed but loyal.", "hermes": "My messenger. He brings me everything first.",
                   "hestia": "My sister. The mountain is lost without her fire.", "hebe": "The cupbearer, too soft on the boy."},
        "feels": {"player": (0.0, 0.1), "ares": (0.5, 0.3), "hermes": (0.6, 0.5), "hestia": (0.7, 0.6), "hebe": (0.5, 0.6)},
        "routines": [routine("holds court from his throne", "agora", "06:00", "19:00"), routine("presides over the sunset feast", "hearth_hall", "19:00", "23:00"),
                     routine("sleeps in his chambers off the hall", "hearth_hall", "23:00", "06:00")],
        "goals": [("At the sunset feast, name the thief and cast him into Tartarus, as I swore.", "at sunset"),
                  ("Have the Flame searched for before the light goes: send Hermes and Ares to search, and wait on my throne in the agora for their report. The king of the gods does not go poking in cupboards.", "today"), ("Hide how fast I am greying.", "today")],
        "memories": [
            memory("Nineteen years ago I lay with a woman of Dion. The boy she bore came up the cloud stair at fourteen. I have never called him son.", LONG_AGO, ["player", "dion"], 8),
            memory("Hestia's cry woke me in the third hour of the night: the Flame was gone.", CRY, ["flame_gone", "hestia", "flame"], 8, "heard"),
            memory("Hermes says Ares saw Ichnos creep from the Hall of the Hearth in the night with the Flame in a bronze lantern.", TOLD_ZEUS, ["flame", "player", "flame_theft"], 8, "told", "hermes", 0.71),
            memory("At first light I swore by the Styx before all the gods in the agora: whoever is named the thief at the sunset feast will be cast down into Tartarus. An oath by the Styx cannot be unsworn.", OATH, ["zeus_oath", "flame"], 9),
            memory("At first light I found a grey hair in my beard. I plucked it before anyone could see.", TOLD_HEBE, ["flame"], 6),
        ],
    },
}

MIND_MEMORY = (
    "MATCH (x) WHERE x.id IN $about AND NOT x:Self WITH collect(x) AS xs "
    "CREATE (m:Memory {id: $id, text: $text, at: $at, importance: $importance, source: $source, confidence: $confidence}) "
    "FOREACH (x IN xs | CREATE (m)-[:ABOUT]->(x)) "
    "WITH m MATCH (t:Character {id: $told_by}) CREATE (m)-[:TOLD_BY]->(t)"
)


def world_view(npc, node_id):
    kinds = {"Place": PLACES, "Item": ITEMS, "Event": EVENTS}
    for label, rows in kinds.items():
        for row in rows:
            if row["id"] == node_id:
                if label == "Event":
                    seen = next((k for who, _, k in row["involved"] if who == npc), row["name"])
                    return label, {"id": node_id, "name": row["name"], "description": seen, "at": row["at"]}
                return label, {"id": node_id, "name": row["name"], "description": row["looks"] if label == "Item" else row["description"]}
    raise KeyError(node_id)


def write_world(db):
    db.execute("CREATE (w:World) SET w = $w", {"w": WORLD})
    add_nodes(db, "Place", [{k: v for k, v in p.items() if k != "in" and v is not None} for p in PLACES])
    add_links(db, "IN", [{"a": p["id"], "b": p["in"]} for p in PLACES if p["in"]])
    add_links(db, "LEADS_TO", [{"a": a, "b": b, "props": props} for a, b, props in ROUTES])
    player, *npcs = [{k: v for k, v in c.items() if k != "at"} for c in PEOPLE]
    add_nodes(db, "Character:Player", [player])
    add_nodes(db, "Character", npcs)
    add_links(db, "AT", [{"a": c["id"], "b": c["at"]} for c in PEOPLE])
    add_nodes(db, "Item", [{k: v for k, v in i.items() if k not in ("at", "held_by")} for i in ITEMS])
    add_links(db, "AT", [{"a": i["id"], "b": i["at"]} for i in ITEMS if i.get("at")])
    add_links(db, "HAS", [{"a": i["held_by"], "b": i["id"]} for i in ITEMS if i.get("held_by")])
    db.execute("CREATE (:Group {id: 'olympians', kind: 'council', name: 'The Olympians', description: 'The great gods who sit in council with Zeus.'})")
    add_links(db, "MEMBER_OF", [{"a": g, "b": "olympians"} for g in OLYMPIANS])
    add_nodes(db, "Event", [{k: e[k] for k in ("id", "name", "description", "at")} for e in EVENTS])
    add_links(db, "AT", [{"a": e["id"], "b": e["place"]} for e in EVENTS])
    add_links(db, "ABOUT", [{"a": e["id"], "b": x} for e in EVENTS for x in e["about"]])
    add_links(db, "INVOLVED_IN", [{"a": who, "b": e["id"], "props": {"role": role, "knows": knows}} for e in EVENTS for who, role, knows in e["involved"]])
    add_links(db, "KNOWS", [{"a": "player", "b": who, "props": {"as": how}} for who, how in KNOWS])
    for a, kind, b, props in RELATIONS:
        add_links(db, kind, [{"a": a, "b": b, "props": props}])
    for place_id in KNOWN_PLACES:
        db.execute(store.VISIT, {"place": place_id, "minute": NOW})


def write_mind(db, npc, mind):
    names = {c["id"]: c["name"] for c in PEOPLE}
    db.execute("CREATE (s:Self {id: $id, name: $name, personality: $personality, voice: $voice})",
               {"id": npc, "name": names[npc], "personality": mind["personality"], "voice": mind["voice"]})
    add_nodes(db, "Character", [{"id": who, "name": names[who], "description": view} for who, view in mind["people"].items()])
    wanted = {x for m in mind["memories"] for x in m["about"]} | {r["at"] for r in mind["routines"]}
    for node_id in sorted(wanted - set(mind["people"]) - {npc}):
        label, row = world_view(npc, node_id)
        add_nodes(db, label, [row])
    add_links(db, "FEELS", [{"a": npc, "b": who, "props": {"trust": t, "liking": l}} for who, (t, l) in mind["feels"].items()])
    for r in mind["routines"]:
        db.execute("MATCH (p:Place {id: $at}) CREATE (:Routine {what: $what, days: $days, from: $from, to: $to})-[:AT]->(p)", r)
    for n, (text, when) in enumerate(mind["goals"], 1):
        db.execute("MATCH (s:Self) CREATE (s)-[:WANTS]->(:Goal {id: $id, text: $text, when: $when, done: false, at: $at})",
                   {"id": f"task_{n}", "text": text, "when": when, "at": NOW})
    for n, m in enumerate(mind["memories"], 1):
        db.execute(MIND_MEMORY, {**m, "id": f"seed_{n}"})
    for thing, place, seen in mind.get("where", []):
        item = next(i for i in ITEMS if i["id"] == thing)
        db.execute("MATCH (i:Item {id: $id}), (p:Place {id: $place}) SET i += $props CREATE (i)-[:AT {seen: $seen}]->(p)",
                   {"id": thing, "place": place, "seen": seen, "props": {k: item[k] for k in ("hidden", "hiding_place") if k in item}})


def build(game_id=GAME):
    store.close_game(game_id)
    shutil.rmtree(store.SAVES / game_id / "npcs", ignore_errors=True)
    (store.SAVES / game_id / "world.rl").unlink(missing_ok=True)
    write_world(store.store(game_id, "world", create=True))
    for npc, mind in MINDS.items():
        write_mind(store.store(game_id, f"npc:{npc}", create=True), npc, mind)
    store.place_on_map(game_id)
    store.close_game(game_id)


if __name__ == "__main__":
    build()
    print(f"built {store.SAVES / GAME}")
