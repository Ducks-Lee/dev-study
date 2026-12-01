"""library/library.proto 에서 파이썬 코드(library/library_pb2.py, library/library_pb2_grpc.py)를 만든다.

실행: s11_api_styles 폴더에서 `python gen_proto.py`. 만든 파일은 저장소에 함께 넣는다(grpcio-tools 없이도 예제가 돌게).
.proto 를 고쳤으면 다시 실행한다. 만든 코드의 grpcio 버전 확인 줄(GRPC_GENERATED_VERSION)은 grpcio-tools 버전을 따른다.
"""

import sys
from pathlib import Path

from grpc_tools import protoc

HERE = Path(__file__).resolve().parent
code = protoc.main(["protoc", f"-I{HERE}", f"--python_out={HERE}", f"--grpc_python_out={HERE}", str(HERE / "library" / "library.proto")])
sys.exit(code)
