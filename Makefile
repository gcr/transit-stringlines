.PHONY: compile-protobufs

compile-protobufs:
	@protoc --proto_path=stringlines_protobufs/ --python_out=pyi_out:stringlines_protobufs/py/ stringlines_protobufs/*.proto
	@uvx fix-protobuf-imports src/stringlines/stringlines_protobufs/
