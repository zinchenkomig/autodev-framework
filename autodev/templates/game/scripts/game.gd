extends RefCounted
## The rules of the game, without drawing or input: main.gd shows them, the tests play them.
## This one is a placeholder — a square that jumps on a tap; the first task replaces it.

var height := 0.0  # the square above the floor, px
var speed := 0.0  # upwards, px/s
var jumps := 0


func tap() -> void:
	if height > 0.0:
		return
	speed = Balance.num("jump_speed")
	jumps += 1


func step(delta: float) -> void:
	if height <= 0.0 and speed <= 0.0:
		return
	speed -= Balance.num("gravity") * delta
	height = maxf(height + speed * delta, 0.0)
	if height == 0.0:
		speed = 0.0
