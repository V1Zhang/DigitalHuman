from pylsl import resolve_streams
streams_all = resolve_streams(wait_time=6)
print("=== All LSL streams ===")
for s in streams_all:
    print(f"name={s.name()}, type={s.type()}, fs={s.nominal_srate()}")
