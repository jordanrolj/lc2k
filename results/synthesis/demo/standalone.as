        lw 0 1 in1
        lw 0 2 in2
        lw 0 3 in3
        lw 0 5 stack
        lw 0 4 entry
        jalr 4 7
        halt
entry   .fill kentry
stack   .fill 61440
in1 .fill -2147483648
in2 .fill -1
in3 .fill 0
kentry noop # frame_bytes 0
b0 noop
        nor 2 2 2
        nor 1 1 1
        nor 2 1 1
        jalr 7 4
