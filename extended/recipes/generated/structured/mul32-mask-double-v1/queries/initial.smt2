; invariant base i=0
(set-logic QF_BV)
(set-option :timeout 1000)
(declare-fun x () (_ BitVec 32))
(declare-fun y () (_ BitVec 32))
(assert (or (distinct #x00000000 (bvmul x (bvand y #x00000000)))
            (distinct x (bvmul x #x00000001))))
(check-sat)
