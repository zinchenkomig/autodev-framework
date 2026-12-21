extends GutTest
## The rules are tested without a screen: tap and step the game as a player and time would.

const Game = preload("res://scripts/game.gd")
const FRAME := 1.0 / 60


func test_a_tap_makes_the_square_jump_and_land() -> void:
	var game := Game.new()
	game.tap()
	game.step(FRAME)
	assert_gt(game.height, 0.0, "it left the floor")
	for i in 600:
		game.step(FRAME)
	assert_eq(game.height, 0.0, "it came back")
	assert_eq(game.jumps, 1)


func test_a_tap_in_the_air_is_ignored() -> void:
	var game := Game.new()
	game.tap()
	game.step(FRAME)
	game.tap()
	assert_eq(game.jumps, 1)
