You directed a vertical short video that happens in $medium, and this picture is
what the camera sees: two moments of each scene (middle and end), in this order, from left to right
and top to bottom: $order.

The scenes:
$scenes_json

The world you wrote:
$world_json

$problems

Look at every frame like a demanding art director and check:
- Is the subject of each scene large, whole, uncovered and recognised in half a second?
- Does each scene show what its narration says, and does something visible change in it?
- Is any thing hidden behind another, cut by the edge, floating or lost in the distance?
- Are signs readable and not on top of each other?
- Are two scenes in a row too similar? Is there an empty scene?

If everything is good, answer {"good": true}. Otherwise answer with good false and the WHOLE
corrected world in the same format (all things and one shot per scene): move things apart so none
covers another (not in a wide row), look at fewer things, change how the camera frames or moves,
or replace weak actions. Keep what already works exactly as it is.

$rules
