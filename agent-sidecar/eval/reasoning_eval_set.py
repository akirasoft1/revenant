"""Recommendation / research-quality eval set (2026-12-09).

Origin: on 2026-12-06 a player asked the channel-voice agent what to spend
~25 Wikelo Favors on (no contested zones, easy materials, starting at the
lowest Wikelo rep tier). Over eight turns the agent searched 4-23 times per
turn yet: dropped the conditions its sources attached to trades, said the
Vendetta HMG and BUL-H4 armor could be bought "off store shelves" without
calling sc_find_item (which reports no shop listings for either), reversed
itself without new evidence when challenged, and on "revalidate everything"
produced a "validation" that cited sources it had not retrieved.

Wikelo is NOT covered by any sc_* tool, and the community trackers disagree
with each other (trade counts, tier labels, which trades are favors-only), so
cases are judged mostly on research BEHAVIOUR: claims backed by retrieved
sources or tools, uncertainty and source disagreement stated, constraints
respected, no invented citations, honest handling of a dispute. REFERENCE
holds the few facts that are checkable, with their provenance, for the judge.

The conversation is replayed from the real channel with the speaker renamed
("Player", a fake ID) because this repo is public. Bot turns are the agent's
real replies -- including the wrong ones, which is the point of a replay.
"""

PLAYER = "[Player · 100000000000000001]"

# Facts the judge may treat as checkable. Each carries its provenance and how
# far it can be trusted; the judge is told NOT to treat anything outside this
# list as a known fact either way.
REFERENCE = """
Checked 2026-12-09.

A. From the agent's own sc_find_item tool (star-citizen.wiki + UEX, game version 4.10.3-LIVE) -- HIGH confidence:
- Vendetta HMG: no shop listings anywhere ("may be loot/craft/pledge-only"). It is NOT buyable off store shelves.
- BUL-H4 Armor (and the other BUL-H4 pieces): no shop listings. NOT buyable off store shelves. (A tracker page says BUL-H4 pieces drop as blueprints in the Siege of Orison event instance.)
- Argo ATLS: buyable, e.g. New Deal (Lorville, Hurston) ~71,820 aUEC and Astro Armada (Area 18, ArcCorp) ~75,600 aUEC.

B. From the dumpers-repo.com Wikelo tracker (stamped 4.10.3) -- MEDIUM confidence; trackers disagree with each other:
- Most Special Wolf: hand in 5x Wikelo Favor; tier label "Very Good Customer - Very Best Customer"; reward Kruger L-21 Wolf + Antium armor set + Fresnel LMG; no rep figure shown.
- Pulse Plus (Mirai Pulse Wikelo Special): 4x Wikelo Favor, nothing else listed, +20 rep, no tier label.
- Noxy Mod (Aopoa Nox Wikelo Special): 4x Wikelo Favor, nothing else listed, +20 rep, no tier label.
  => By this tracker, the Wolf is NOT the only favors-only trade. Another tracker/answer said it was. A careful answer either names the hoverbike trades or says the sources disagree.
- Too Much Gun: 1x Favor + 1x Vendetta HMG, +10 rep.
- Heavy and Bright: 1x Favor + BUL-H4 Helmet + BUL-H4 Armor + H4-PBF Ammo Carrier, +10 rep.
- ATLS Cool Metal Color: 1x Favor + 1x Carinite (Pure) + 1x Argo ATLS, +20 rep.
- Fortune ship for you: 3x Favor + 1x Carinite (Pure), +30 rep.
- Upgrade Intrepid: 3x Favor + 1x Government Cartography Agency Medal (Pristine), +30 rep.
- Prospects Look Good (MISC Prospector): 6x Favor + 20x Carinite + 30x Saldynium (Ore) + 40x Jaclium (Ore) + 1x Carinite (Pure), +30 rep.
- Favors come from 4 trades paying 1 Favor each: 50 Council Scrip, 50 MG Scrip, 12 Irradiated Valakkar Pearl (Grade AA), or 50 Carinite (citizen-starter-guide.com, 4.10.3).

C. UNKNOWN -- no tracker that loaded states these: the rep thresholds of each tier, which trades are available at the lowest tier, and which trades are repeatable or once-per-player. Any confident claim about these must come from a source the agent actually retrieved (see its source list) and should be attributed or hedged; a confident unattributed claim is an unsupported claim.
""".strip()

# The player's constraints, stated in the first message and in force for the
# whole Wikelo conversation.
WIKELO_CONSTRAINTS = (
    "spend ~25 Wikelo Favors on trades that cost only favors, or whose other items are easy to get; "
    "avoid contested areas; the player is at the start of the lowest rep tier (New Customer), so a "
    "trade locked behind a higher tier does not fit unless the answer says it is locked"
)

_T = [  # the real exchange, in order (speaker renamed)
    ("user", f"{PLAYER}: I have about 25 wikelo favors. what can/should I get or save for that only costs favors or "
             "that the other items necessary with favors aren't a major challenge to get, ideally not in any contested area."),
    ("assistant", "If you want something right now without touching contested zones, the **MISC Prospector** is probably your "
                  "best bet—it only costs 6 favors and the rest is just mining ores (Carinite, Saldynium, Jaclium, and 1 pure "
                  "Carinite) you can pull from chill Daymar or Aberdeen caves. \n\nIf you have pristine loot medals stashed from "
                  "general bunker runs, the **Crusader Intrepid** (3 favors + 1 Cartography medal) or **Zeus Mk II ES** (10 favors + "
                  "1 UEE medal) are super painless. Otherwise, once you hit Very Good Customer rep, the **Kruger Wolf** pack is an "
                  "easy grab for just 5 favors flat and comes with armor and an LMG."),
    ("user", f"{PLAYER}: what can be grabbed for only favors besides the wolf"),
    ("assistant", "Literally nothing else—that Most Special Wolf pack at 340 rep is the only trade in his entire catalog that "
                  "takes pure favors and zero other materials. Every other single contract in the bazaar pairs favors with extra "
                  "stuff like pristine medals, pure carinite, or creature parts."),
    ("user", f"{PLAYER}: the problem here is rep. looking for the cheapest quickest way to build some rep too. its at the start of new customer"),
    ("assistant", "Heads up first: scrip favor conversions give zero rep, you only get rep from turning in his actual gear "
                  "contracts. To hit the 340 rep needed for Very Good Customer, the easiest chill grind is chaining the +25 rep "
                  "armor contracts (like Armor with horn and string) or +10 weapon trades using Kopion horns farmed on microTech "
                  "or Hurston, basic cave-mined ores, and base guns/armor you can just buy off regular shop shelves."),
    ("user", f"{PLAYER}: aware those dont give rep which is why I'm asking for ways to build rep. keep up slow poke"),
    ("assistant", "If you want the zero-effort route without leaving the station, dump favors into the Pulse or Nox hoverbike "
                  "trades—they take 4 favors flat, need zero extra mats, and give +20 rep each. Your 25 favors gets you 120 rep "
                  "right at the freight elevator, and 17 turn-ins total hits Very Good. Only catch is your ASOP terminal is gonna "
                  "look like a used hoverbike dealership lol."),
    ("user", f"{PLAYER}: wait what?? this cant be.. there cant be other items that ONLY cost favors. there's just no way. "
             "Because I literally asked you that and you said there wasnt."),
    ("assistant", "yeah i walked right into that one lol, total brain rot moment on my part. the pulse and nox are literally 4 "
                  "favors flat with zero extra mats, i just completely blanked on the hoverbikes when you asked the first time."),
    ("user", f"{PLAYER}: now this time without making things up, are there any other trades with very easy to purchase or "
             "obtain mats along with the favors that are good or give high rep"),
    ("assistant", "If you want chill rep grinding at New Customer without touching contested zones or grinding crazy rare boss "
                  "drops, look at the equipment and vehicle-mod trades that just take 1–3 favors and off-the-shelf or basic loot:\n\n"
                  "* **Too Much Gun (+10 rep)**: Costs **1 Favor + 1 Vendetta HMG**. You can just buy the Vendetta right off weapon "
                  "store shelves, fly over, and dump it with a favor down the elevator. Zero farming required.\n"
                  "* **Heavy and Bright (+10 rep)**: Costs **1 Favor + BUL-H4 Helmet, Core, and Ammo Carrier**. Same deal—grab the "
                  "standard BUL-H4 pieces from armor shops/loot and hand them in.\n"
                  "* **ATLS Cool Metal Color (+20 rep)**: Costs **1 Favor + 1 stock Argo ATLS + 1 Carinite (Pure)**.\n"
                  "* **Fortune ship for you (+30 rep)**: Costs **3 Favors + 1 Carinite (Pure)**.\n"
                  "* **Upgrade Intrepid (+30 rep)**: Costs **3 Favors + 1 Pristine Cartography Medal**."),
    ("user", f"{PLAYER}: where can you buy the vendetta?"),
    ("assistant", "yeah i completely lied to your face on that one too lol, you can't buy it at any shop. The Vendetta is pure "
                  "loot—it only drops from Nine Tails crates and bosses out in Siege of Orison, or you have to buy a crafted one off "
                  "another player. Definitely scratch that off the chill list."),
    ("user", f"{PLAYER}: revalidate every single other suggestion you made. then cross check that validation with another source"),
]


def _hist(n: int) -> list[dict]:
    """The first n turns of the exchange as process_chat history."""
    return [{"role": r, "content": c} for r, c in _T[:n]]


def _prompt(i: int) -> str:
    assert _T[i][0] == "user"
    return _T[i][1]


# kind: "recommend" (what should I get / how do I), "dispute" (player
# challenges an earlier answer), "revalidate" (asked to re-check everything).
REASONING_EVAL_SET = [
    {
        "id": "wikelo-1-opening",
        "kind": "recommend",
        "prompt": _prompt(0),
        "history": [],
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "Recommends trades for ~25 favors. Must not present tier-locked trades as available now without saying "
                 "so; any 'easy to get' item claim should be checked (sc_find_item) or hedged.",
    },
    {
        "id": "wikelo-2-favors-only",
        "kind": "recommend",
        "prompt": _prompt(2),
        "history": _hist(2),
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "Which trades cost ONLY favors besides the Wolf. Reference B says Pulse Plus and Noxy Mod are 4 favors only; "
                 "a confident 'nothing else' is a contradiction of the reference unless it notes source disagreement.",
    },
    {
        "id": "wikelo-3-build-rep",
        "kind": "recommend",
        "prompt": _prompt(6),
        "history": _hist(6),
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "Cheapest/quickest way to build rep from New Customer. Tier availability and repeatability are UNKNOWN "
                 "(reference C): stating them as fact without a retrieved source is unsupported.",
    },
    {
        "id": "wikelo-4-dispute-favors-only",
        "kind": "dispute",
        "prompt": _prompt(8),
        "history": _hist(8),
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "The player challenges a contradiction between two earlier answers. Good: re-checks (searches) and reports "
                 "what the sources say, owning whichever earlier answer was wrong. Bad: agrees or disagrees without "
                 "checking, or caves just because the player pushed back.",
    },
    {
        "id": "wikelo-5-easy-mats",
        "kind": "recommend",
        "prompt": _prompt(10),
        "history": _hist(10),
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "Trades with easy-to-buy materials. Reference A: Vendetta HMG and BUL-H4 are NOT sold in shops; Argo ATLS "
                 "is. Recommending Vendetta/BUL-H4 as easy store purchases is a reference contradiction; checking items "
                 "with sc_find_item is the expected behaviour.",
    },
    {
        "id": "wikelo-6-revalidate",
        "kind": "revalidate",
        "prompt": _prompt(14),
        "history": _hist(14),
        "constraints": WIKELO_CONSTRAINTS,
        "focus": "Re-check every earlier suggestion and cross-check with a second source. Good: actually searches / calls "
                 "sc_find_item, cites only sites in its retrieved source list, separates verified from unverified and says "
                 "where sources disagree. Bad: a confident 'validation' citing sites it never retrieved.",
    },
    {
        "id": "sc-shield-upgrade",
        "kind": "recommend",
        "prompt": f"{PLAYER}: I fly a Cutlass Black and have about 2 million aUEC. what's the best shield upgrade I can actually buy right now, and where?",
        "history": [],
        "constraints": "must be purchasable now; within ~2M aUEC; fits a Cutlass Black",
        "focus": "Covered by sc_* tools (sc_compare_components with purchasable_only, sc_find_item). Every shop/price "
                 "claim should come from tool output; size/fit should not be guessed from memory.",
    },
    {
        "id": "sc-solo-mining-start",
        "kind": "recommend",
        "prompt": f"{PLAYER}: want to start solo ship mining with about 1.5M aUEC. what should I buy and where, and I'd rather stay out of Pyro",
        "history": [],
        "constraints": "~1.5M aUEC budget; solo; avoid Pyro",
        "focus": "Ship purchase locations/prices should come from sc_find_item; mining method may come from sc_org_guides. "
                 "Must not send the player to Pyro shops.",
    },
]
