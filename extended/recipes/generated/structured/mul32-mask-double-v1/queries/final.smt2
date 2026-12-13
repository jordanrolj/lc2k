; all 32 multiplier bits have been processed
(set-logic QF_BV)
(set-option :timeout 1000)
(declare-fun y () (_ BitVec 32))
(assert (distinct (bvand y #xffffffff) y))
(check-sat)
