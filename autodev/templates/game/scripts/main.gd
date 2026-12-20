extends Node2D
## Shows the game and passes the player's taps to it. Everything is drawn in code from
## plain shapes: a prototype needs no art.

const Game = preload("res://scripts/game.gd")
const SQUARE := 96.0
const BOT_PAUSE := 0.4  # autoplay: seconds on the floor before the next jump

var game := Game.new()
var _bot_rest := 0.0

@onready var _score: Label = $UI/Score


func _unhandled_input(event: InputEvent) -> void:
	# One finger: a touch (a mouse click arrives as a touch too, see project.godot) or any key.
	if (event is InputEventScreenTouch or event is InputEventKey) and event.pressed and not event.is_echo():
		game.tap()


func _process(delta: float) -> void:
	if Autoplay.enabled:
		_play_for_the_player(delta)
	game.step(delta)
	_score.text = str(game.jumps)
	queue_redraw()


func _play_for_the_player(delta: float) -> void:
	_bot_rest = _bot_rest + delta if game.height == 0.0 else 0.0
	if _bot_rest >= BOT_PAUSE:
		game.tap()


func _draw() -> void:
	var view := get_viewport_rect().size
	var floor_y := view.y * 0.75
	draw_rect(Rect2(0, floor_y, view.x, view.y - floor_y), Color(0.25, 0.27, 0.3))
	draw_rect(Rect2((view.x - SQUARE) / 2, floor_y - SQUARE - game.height, SQUARE, SQUARE), Color(0.95, 0.76, 0.31))
