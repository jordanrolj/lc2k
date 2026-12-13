kentry noop
        # frame_bytes 0
b0 noop
        lw 0 3 c0
        nor 0 2 4
        add 0 0 2
        beq 0 0 b1
b3 noop
        add 1 1 1
        add 3 3 3
        beq 3 0 b4
b1 noop # LC2K_MUL_LOOP {"label":"b1","role":"header","rounds":32,"site_id":"mul32.0","template_id":"mul32-mask-double-v1"}
        nor 3 3 6
        nor 4 6 6
        beq 6 0 b3
b2 noop
        add 2 1 2
        beq 0 0 b3
b4 noop
        add 2 0 1
        jalr 7 4
c0 .fill 1
