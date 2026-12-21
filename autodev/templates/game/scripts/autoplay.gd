extends Node
## `?autoplay` in the address (in the editor or a desktop build: `-- --autoplay` on the command
## line) makes the game play itself, so a check or a screenshot shows a real run without a finger.
## The game asks `Autoplay.enabled` and taps for the player. Random numbers are seeded then, so
## every such run goes the same way.

var enabled := false


func _ready() -> void:
	if OS.has_feature("web"):
		enabled = JavaScriptBridge.eval("new URLSearchParams(location.search).has('autoplay')", true)
	else:
		enabled = "--autoplay" in OS.get_cmdline_user_args()
	if enabled:
		seed(1)
