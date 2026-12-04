"""실험 2의 Python 쪽. 없는 키를 읽는 실수가 어디서 드러나는가."""
counts = {"m1": 2}
try:
    print(counts["m2"] + 1)
except KeyError as e:
    print("dict[키] 로 없는 키: KeyError", e)

missing = counts.get("m2")
try:
    print(missing + 1)
except TypeError as e:
    print("get 으로 받은 None 에 1 더하기: TypeError", e)
