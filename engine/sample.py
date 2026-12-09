import shutil

from engine import store

WORLD = """
CREATE
  (:World {id: 'world', name: 'Brackenford', minute: 4020,
    art_style: 'painterly storybook illustration, muted earthy autumn palette, soft textured brushwork',
    setting: 'A river village in a low-fantasy middle ages, late autumn.',
    description: 'A muddy village where the road crosses the river. Day 3, dusk.'}),

  (village:Place {id: 'brackenford', kind: 'village', name: 'Brackenford', description: 'Thatched houses around a square, a mill on the river, woods to the north.', looks: 'A cluster of thatched timber houses on a muddy riverbank, a humpbacked stone bridge, a waterwheel, dark oak woods behind.'}),
  (square:Place {id: 'square', kind: 'street', name: 'Market Square', description: 'Trampled mud, a well and an empty market stall.', looks: 'Open patch of churned brown mud, a round stone well with a wooden bucket, one empty wooden market stall, thatched houses on every side.'}),
  (inn:Place {id: 'inn', kind: 'building', enclosed: true, name: 'The Drowned Lantern', description: 'The only inn, smoky and warm.', looks: 'Two-storey timber and wattle inn with a sagging thatched roof, a green lantern over the door, smoke rising from the chimney.'}),
  (taproom:Place {id: 'taproom', kind: 'room', name: 'Taproom', description: 'Long tables, a fire, a barrel of ale behind the counter.', looks: 'Low beamed room, long scarred oak tables and benches, a stone hearth with a log fire, an ale barrel behind a wooden counter, tallow candles.'}),
  (cellar:Place {id: 'cellar', kind: 'room', name: 'Inn Cellar', description: 'Cold and dark; a gap in the rows of casks.', looks: 'Cramped stone cellar with an earthen floor, oak casks on wooden racks with a two-cask gap, one candle, cobwebs.'}),
  (forge:Place {id: 'forge', kind: 'building', enclosed: false, name: 'The Forge', description: 'An open smithy that smells of coal and hot iron.', looks: 'Open-sided smithy under a slate roof, a glowing charcoal hearth with leather bellows, a black anvil on a stump, tongs and horseshoes on the wall.'}),
  (bridge:Place {id: 'bridge', kind: 'street', name: 'Old Bridge', description: 'A stone bridge; a sunken rowboat shows below it.', looks: 'Narrow humpbacked bridge of grey stone over a fast brown river, moss on the parapet, the bow of a sunken rowboat showing in the water below.'}),
  (mill:Place {id: 'mill', kind: 'building', enclosed: true, name: 'Watermill', description: 'Oswin\\'s mill, its wheel stopped for want of a gear.', looks: 'Stone watermill with a large wooden wheel standing still in the millrace, flour dust on the doorstep, grain sacks stacked by the wall.'}),
  (woods:Place {id: 'woods', kind: 'wilds', name: 'Bracken Woods', description: 'Oak and bracken, a charcoal burners\\' track.', looks: 'Dense oak woods, waist-high rust-brown bracken, a muddy cart track, a big oak split by lightning.'}),
  (isle:Place {id: 'isle', kind: 'island', name: 'Heron Isle', description: 'A reedy island mid-river, reachable only by boat.', looks: 'Low island of tall grey reeds in the middle of the river, a few willows, herons standing in the shallows.'}),

  (square)-[:IN]->(village), (inn)-[:IN]->(village), (forge)-[:IN]->(village), (bridge)-[:IN]->(village),
  (mill)-[:IN]->(village), (woods)-[:IN]->(village), (isle)-[:IN]->(village),
  (taproom)-[:IN]->(inn), (cellar)-[:IN]->(inn),

  (square)-[:LEADS_TO {minutes: 1}]->(taproom),
  (taproom)-[:LEADS_TO {minutes: 1}]->(cellar),
  (square)-[:LEADS_TO {minutes: 2}]->(forge),
  (square)-[:LEADS_TO {minutes: 3}]->(bridge),
  (bridge)-[:LEADS_TO {minutes: 4, door: 'heavy oak door with an iron lock', locked: true, key: 'mill_key'}]->(mill),
  (bridge)-[:LEADS_TO {minutes: 10}]->(woods),

  (player:Character:Player {id: 'player', name: 'Stranger', description: 'A traveller who walked in at dusk.', coins: 5, looks: 'Woman of about thirty, lean, short dark hair, weathered face, mud-spattered grey hooded cloak, worn leather boots, a small pack on the back.'}),
  (brenna:Character {id: 'brenna', name: 'Brenna', description: 'Innkeeper of the Drowned Lantern, sharp-eyed and talkative.', looks: 'Stout woman of about fifty, red cheeks, grey-streaked auburn hair in a bun, sleeves rolled up, stained linen apron over a green wool dress.'}),
  (tomas:Character {id: 'tomas', name: 'Tomas', description: 'The village smith, big, slow-spoken, honest.', looks: 'Huge broad-shouldered man of about forty, shaved head, thick black beard, scorched leather apron, bare forearms covered in burn scars.'}),
  (oswin:Character {id: 'oswin', name: 'Oswin', description: 'The miller, the richest man in the village and the most suspicious.', coins: 140, looks: 'Thin stooped man of about sixty, pinched face, white hair under a black felt cap, fine dark blue wool coat dusted with flour, a fat purse on his belt.'}),
  (pip:Character {id: 'pip', name: 'Pip', description: 'The smith\\'s apprentice, fifteen, quick hands.', looks: 'Skinny boy of fifteen, freckles, messy straw-blond hair, patched brown tunic too big for him, mud up to his knees.'}),

  (player)-[:AT]->(square), (brenna)-[:AT]->(taproom), (oswin)-[:AT]->(taproom),
  (tomas)-[:AT]->(forge), (pip)-[:AT]->(woods),

  (council:Group {id: 'council', kind: 'council', name: 'Village Council', description: 'The three who decide village matters.'}),
  (crew:Group {id: 'forge_crew', kind: 'crew', name: 'Forge Crew', description: 'Tomas and his apprentice.'}),
  (brenna)-[:MEMBER_OF]->(council), (oswin)-[:MEMBER_OF]->(council),
  (tomas)-[:MEMBER_OF]->(crew), (pip)-[:MEMBER_OF]->(crew),

  (staff:Item {id: 'walking_staff', kind: 'weapon', name: 'Walking staff', description: 'Ash wood, iron-shod.', looks: 'Shoulder-high staff of pale ash wood with an iron-shod tip and a leather grip.'}),
  (hammer:Item {id: 'hammer', kind: 'tool', name: 'Smith\\'s hammer', description: 'Heavy, worn smooth.', looks: 'Heavy smith hammer, square iron head, dark wooden handle worn smooth.'}),
  (casks:Item {id: 'ale_casks', kind: 'drink', name: 'Two casks of ale', description: 'Brenna\\'s mark burned on the lids, hidden under bracken.', looks: 'Two small oak casks with iron hoops and a lantern mark burned into the lids, half hidden under bracken.'}),
  (gear:Item {id: 'gear_wheel', kind: 'part', name: 'Gear wheel', description: 'A wooden mill gear with half its iron teeth.', unfinished: true, looks: 'Cartwheel-sized wooden gear, half its teeth capped in bright new iron, half bare.'}),
  (boat:Item {id: 'rowboat', kind: 'vehicle', name: 'Rowboat', description: 'Oswin\\'s boat, sunk under the bridge.', broken: true, looks: 'Small wooden rowboat sunk to its gunwales in the river, green with weed.'}),
  (millkey:Item {id: 'mill_key', kind: 'key', name: 'Mill key', description: 'Oswin\\'s key to the mill door; he locks up whenever he leaves.', looks: 'Long black iron key with a ring bow, on a loop of leather cord.'}),
  (box:Item {id: 'strongbox', kind: 'container', name: 'Strongbox', description: 'Iron-bound, locked, buried in the reeds.', looks: 'Small iron-bound oak chest with a heavy padlock, caked in river mud.'}),
  (player)-[:HAS]->(staff), (tomas)-[:HAS]->(hammer), (oswin)-[:HAS]->(millkey),
  (casks)-[:AT]->(woods), (gear)-[:AT]->(forge), (boat)-[:AT]->(bridge), (box)-[:AT]->(isle),

  (theft:Event {id: 'cellar_theft', name: 'Ale gone from the cellar', at: 3300, description: 'Brenna found two casks missing and said so loudly in the square.'}),
  (sinking:Event {id: 'boat_sank', name: 'The rowboat sank', at: 300, description: 'Oswin\\'s rowboat went down under the bridge in a flood.'}),
  (theft)-[:AT]->(cellar), (sinking)-[:AT]->(bridge),

  (brenna)-[:OWNS]->(inn), (brenna)-[:OWNS]->(casks),
  (oswin)-[:OWNS]->(mill), (oswin)-[:OWNS]->(boat), (oswin)-[:OWNS]->(box),
  (tomas)-[:WORKS_AT]->(forge), (pip)-[:WORKS_AT]->(forge),
  (brenna)-[:KNOWS {as: 'friend'}]->(tomas),
  (brenna)-[:KNOWS {as: 'customer'}]->(oswin),
  (tomas)-[:KNOWS {as: 'apprentice'}]->(pip),
  (oswin)-[:KNOWS {as: 'customer'}]->(tomas),
  (pip)-[:KNOWS {as: 'neighbour'}]->(brenna),
  (tomas)-[:OWES {amount: 12}]->(brenna),
  (oswin)-[:OWES {amount: 20}]->(tomas),
  (pip)-[:TOOK]->(casks)
"""

MINDS = {
    "brenna": """
CREATE
  (me:Self {id: 'brenna', name: 'Brenna', personality: 'Warm to regulars, cold to cheats, cannot keep a secret for long. Runs the inn alone since her husband died.', voice: 'Quick, teasing, calls everyone love.'}),
  (tomas:Character {id: 'tomas', name: 'Tomas', description: 'A good man who is bad with money.'}),
  (oswin:Character {id: 'oswin', name: 'Oswin', description: 'Drinks here every night and tips nobody.'}),
  (pip:Character {id: 'pip', name: 'Pip', description: 'Tomas\\'s lad. Always somewhere he should not be.'}),
  (cellar:Place {id: 'cellar', name: 'my cellar', description: 'Two casks short.'}),
  (casks:Item {id: 'ale_casks', name: 'my two best casks', description: 'Stolen. I want them back.'}),
  (me)-[:FEELS {trust: 0.6, liking: 0.7}]->(tomas),
  (me)-[:FEELS {trust: 0.1, liking: -0.2}]->(oswin),
  (me)-[:FEELS {trust: -0.3, liking: 0.4}]->(pip),
  (taproom:Place {id: 'taproom', name: 'my taproom', description: 'Warm and full every night; my living.'}),
  (:Routine {what: 'runs the inn', days: 'every day', from: '07:00', to: '23:00'})-[:AT]->(taproom),
  (me)-[:WANTS]->(:Goal {id: 'find_casks', text: 'Find out who took the two casks from the cellar.', when: 'today', done: false, at: 4020}),
  (me)-[:WANTS]->(:Goal {id: 'collect_debt', text: 'Get the 12 coins Tomas owes me.', when: 'before market day', done: false, at: 4020}),
  (m1:Memory {text: 'Two of my best casks were gone from the cellar this morning.', at: 3300, importance: 7}),
  (m2:Memory {text: 'Pip was hanging round the back door at closing time last night.', at: 2820, importance: 5}),
  (m3:Memory {text: 'Tomas still owes me 12 coins for the winter ale.', at: 2400, importance: 4}),
  (m4:Memory {text: 'I told Oswin I think Pip took the ale.', at: 3600, importance: 3}),
  (m5:Memory {text: 'Tomas says Pip came in late the morning my casks went, with mud to his knees.', at: 3340, importance: 5, source: 'told', confidence: 0.71}),
  (m1)-[:ABOUT]->(cellar), (m1)-[:ABOUT]->(casks),
  (m2)-[:ABOUT]->(pip), (m2)-[:ABOUT]->(cellar),
  (m3)-[:ABOUT]->(tomas),
  (m4)-[:ABOUT]->(oswin), (m4)-[:ABOUT]->(pip),
  (m5)-[:ABOUT]->(pip), (m5)-[:TOLD_BY]->(tomas)
""",
    "tomas": """
CREATE
  (me:Self {id: 'tomas', name: 'Tomas', personality: 'Patient, proud of his work, slow to anger and slow to forgive. Protective of Pip.', voice: 'Few words, long pauses, talks about iron.'}),
  (brenna:Character {id: 'brenna', name: 'Brenna', description: 'Best friend I have. I owe her money and it shames me.'}),
  (oswin:Character {id: 'oswin', name: 'Oswin', description: 'Pays late and haggles every nail.'}),
  (pip:Character {id: 'pip', name: 'Pip', description: 'My apprentice. Good hands, empty head.'}),
  (gear:Item {id: 'gear_wheel', name: 'the mill gear', description: 'Half the teeth done.'}),
  (me)-[:FEELS {trust: 0.8, liking: 0.6}]->(brenna),
  (me)-[:FEELS {trust: -0.4, liking: -0.1}]->(oswin),
  (me)-[:FEELS {trust: 0.3, liking: 0.6}]->(pip),
  (forge:Place {id: 'forge', name: 'my forge', description: 'Where I work.'}),
  (taproom:Place {id: 'taproom', name: 'the taproom', description: 'Brenna keeps it warm.'}),
  (:Routine {what: 'works the forge', days: 'every day but the rest day', from: '08:00', to: '18:00'})-[:AT]->(forge),
  (:Routine {what: 'drinks at the inn', days: 'every day', from: '19:00', to: '22:00'})-[:AT]->(taproom),
  (me)-[:WANTS]->(:Goal {id: 'finish_gear', text: 'Finish the gear wheel for the mill.', when: 'before market day', done: false, at: 4020}),
  (me)-[:WANTS]->(:Goal {id: 'pay_brenna', text: 'Pay Brenna the 12 coins once Oswin pays me.', done: false, at: 4020}),
  (m1:Memory {text: 'Oswin paid half for the gear wheel and says the rest comes after harvest.', at: 1000, importance: 6}),
  (m2:Memory {text: 'Brenna asked twice this week about the 12 coins.', at: 2400, importance: 4}),
  (m3:Memory {text: 'Pip came in late this morning, yawning, with mud to his knees.', at: 3240, importance: 5, source: 'saw', confidence: 1.0}),
  (m1)-[:ABOUT]->(oswin), (m1)-[:ABOUT]->(gear),
  (m2)-[:ABOUT]->(brenna),
  (m3)-[:ABOUT]->(pip)
""",
    "oswin": """
CREATE
  (me:Self {id: 'oswin', name: 'Oswin', personality: 'Clever, greedy, afraid of being robbed. Trusts coin more than people.', voice: 'Polite on the surface, every sentence a bargain.'}),
  (brenna:Character {id: 'brenna', name: 'Brenna', description: 'Useful: she hears everything.'}),
  (tomas:Character {id: 'tomas', name: 'Tomas', description: 'Slow. My mill has stood idle a week.'}),
  (pip:Character {id: 'pip', name: 'Pip', description: 'A thief, according to Brenna.'}),
  (isle:Place {id: 'isle', name: 'Heron Isle', description: 'Where my strongbox is buried. Nobody else knows.'}),
  (boat:Item {id: 'rowboat', name: 'my rowboat', description: 'Sunk. The only way to the isle.'}),
  (box:Item {id: 'strongbox', name: 'my strongbox', description: 'Forty gold crowns.'}),
  (me)-[:FEELS {trust: 0.4, liking: 0.3}]->(brenna),
  (me)-[:FEELS {trust: 0.2, liking: -0.3}]->(tomas),
  (me)-[:FEELS {trust: -0.6, liking: -0.5}]->(pip),
  (mill:Place {id: 'mill', name: 'my mill', description: 'Idle until Tomas finishes the gear.'}),
  (taproom:Place {id: 'taproom', name: 'the taproom', description: 'Where the village talks.'}),
  (:Routine {what: 'runs the mill', days: 'every day', from: '07:00', to: '17:00'})-[:AT]->(mill),
  (:Routine {what: 'sits at the inn', days: 'every day', from: '18:00', to: '22:00'})-[:AT]->(taproom),
  (me)-[:WANTS]->(:Goal {id: 'raise_boat', text: 'Get the rowboat raised and mended so I can reach my strongbox.', when: 'this week', done: false, at: 4020}),
  (me)-[:WANTS]->(:Goal {id: 'hurry_gear', text: 'Press Tomas to finish the gear wheel.', when: 'tomorrow', done: false, at: 4020}),
  (m1:Memory {text: 'I buried my strongbox in the reeds on Heron Isle.', at: 60, importance: 9}),
  (m2:Memory {text: 'The flood sank my rowboat under the bridge.', at: 300, importance: 7}),
  (m3:Memory {text: 'Brenna says Pip stole two casks of her ale.', at: 3600, importance: 5, source: 'told', confidence: 0.64}),
  (m4:Memory {text: 'Tomas has still not finished my gear wheel.', at: 3900, importance: 4}),
  (m1)-[:ABOUT]->(box), (m1)-[:ABOUT]->(isle),
  (m2)-[:ABOUT]->(boat),
  (m3)-[:ABOUT]->(pip), (m3)-[:TOLD_BY]->(brenna),
  (m4)-[:ABOUT]->(tomas)
""",
    "pip": """
CREATE
  (me:Self {id: 'pip', name: 'Pip', personality: 'Bold, restless, wants to leave the village and see a city. Lies easily, feels bad later.', voice: 'Fast, cheeky, too many questions.'}),
  (brenna:Character {id: 'brenna', name: 'Brenna', description: 'Watches me like a hawk lately.'}),
  (tomas:Character {id: 'tomas', name: 'Tomas', description: 'Like a father, if fathers shouted about tongs.'}),
  (oswin:Character {id: 'oswin', name: 'Oswin', description: 'Rich old miser.'}),
  (woods:Place {id: 'woods', name: 'Bracken Woods', description: 'The casks are under the bracken by the split oak.'}),
  (casks:Item {id: 'ale_casks', name: 'the two casks', description: 'Worth a road fare to the city if I find a buyer.'}),
  (me)-[:FEELS {trust: 0.7, liking: 0.8}]->(tomas),
  (me)-[:FEELS {trust: 0.2, liking: 0.5}]->(brenna),
  (me)-[:FEELS {trust: -0.2, liking: -0.4}]->(oswin),
  (forge:Place {id: 'forge', name: 'the forge', description: 'Where Tomas works me to the bone.'}),
  (:Routine {what: 'works at the forge', days: 'every day but the rest day', from: '08:00', to: '18:00'})-[:AT]->(forge),
  (me)-[:WANTS]->(:Goal {id: 'sell_casks', text: 'Sell the two casks before Brenna finds them.', when: 'tonight', done: false, at: 4020}),
  (me)-[:WANTS]->(:Goal {id: 'save_for_road', text: 'Save coins for the road to the city.', done: false, at: 4020}),
  (m1:Memory {text: 'I rolled two casks out of the inn cellar and hid them in the woods.', at: 2850, importance: 8}),
  (m2:Memory {text: 'Brenna gave me a long look across the square today.', at: 3700, importance: 5}),
  (m3:Memory {text: 'Tomas says Oswin still owes him for the gear wheel.', at: 3400, importance: 3, source: 'told', confidence: 0.74}),
  (m1)-[:ABOUT]->(casks), (m1)-[:ABOUT]->(woods), (m1)-[:ABOUT]->(brenna),
  (m2)-[:ABOUT]->(brenna),
  (m3)-[:ABOUT]->(oswin), (m3)-[:ABOUT]->(tomas), (m3)-[:TOLD_BY]->(tomas)
""",
}


def build(game_id="sample"):
    store.close_game(game_id)
    shutil.rmtree(store.SAVES / game_id, ignore_errors=True)
    store.store(game_id, "world", create=True).execute(WORLD)
    for npc, cypher in MINDS.items():
        store.store(game_id, f"npc:{npc}", create=True).execute(cypher)
    store.place_on_map(game_id)
    store.close_game(game_id)


if __name__ == "__main__":
    build()
    print(f"built {store.SAVES / 'sample'}")
