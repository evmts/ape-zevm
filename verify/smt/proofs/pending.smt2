; Model ZevmProvider.get_block("pending"). now is int(time.time()).
; valid indicates that _next_time exists; an explicit schedule can override
; the wall clock and is not assumed to be in the future.
(set-logic QF_LIA)
(declare-const valid Bool)
(declare-const head Int)
(declare-const scheduledHead Int)
(declare-const scheduled Int)
(declare-const latest Int)
(declare-const now Int)
(declare-const offset Int)
(declare-const delta Int)
(assert (and (>= head 0) (>= scheduledHead 0) (>= latest 0)
             (>= scheduled 0) (>= now 0) (>= offset 0) (> delta 0)))
(define-fun active () Bool (and valid (= scheduledHead head)))
(define-fun pending ((height Int) (clock Int) (stamp Int)) Int
  (ite (and valid (= scheduledHead height))
       stamp
       (ite (> (+ latest 1) (+ clock offset)) (+ latest 1) (+ clock offset))))
(define-fun result () Int (pending head now scheduled))
(define-fun later () Int (pending head (+ now delta) scheduled))
(push)
; Boundary witness: wall time ties the head, then overtakes the minimum.
(assert (and valid (< scheduledHead head) (= (+ now offset) latest) (> delta 1)))
(check-sat)
(pop)
; Look for a counterexample to any of the following properties.
(assert (or
  ; The unscheduled result is the least strictly increasing, clock-respecting time.
  (and (not active) (or (<= result latest) (< result (+ now offset))
                        (and (> result (+ latest 1)) (> result (+ now offset)))))
  ; Advancing the wall clock cannot decrease pending or move it faster than elapsed time.
  (or (< later result) (> later (+ result delta)))
  ; An active schedule is invariant under passage of wall time.
  (and active (distinct later scheduled))
  ; A stale timestamp value cannot affect the next pending block.
  (and (<= scheduledHead head)
       (distinct (pending (+ head 1) now scheduled)
                 (pending (+ head 1) now (+ scheduled delta))))
  ; Advancing the clock past the head removes all unscheduled head-time lag.
  (and (not active) (> (+ now offset delta) latest) (distinct later (+ now offset delta)))))
(check-sat)
