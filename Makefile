.PHONY: compile-protobufs

compile-protobufs:
	@uv run python -m grpc_tools.protoc --proto_path=src/stringlines/proto_definitions/ --python_out=pyi_out:src/stringlines/proto_definitions/py/ src/stringlines/proto_definitions/*.proto
	@uvx fix-protobuf-imports src/stringlines/proto_definitions/py/
