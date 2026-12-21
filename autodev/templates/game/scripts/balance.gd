extends Node
## Every number that shapes how the game feels, read from balance.json:
## tune the game there, not in the code.

var _values: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://balance.json"))


func num(key: String) -> float:
	assert(_values.has(key), "balance.json has no \"%s\"" % key)
	return _values[key]
