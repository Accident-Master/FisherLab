version 18
assert c(stata_version)==18 & c(MP)==1
set more off
set type double
set seed 3321807
set sortseed 3321807
set processors 1
local random @RANDOM@
local last @END@
local at @AT@
local maxr @MAXR@
foreach cmd in reghdfe csdid {
    capture noisily which `cmd'
}
import delimited using econ_multi.csv, clear numericcols(_all) asdouble
isid id t
sort id t

frame create multi_res str24 outcome double(n units end_r coef se lo hi p rc perm_attempts perm_failed perm_extreme perm_p observed_check) str40 reason
frame create multi_perm str24 outcome long(attempt) double(estimate observed) byte(failed) long(rng_seed)
frame create post_desc str24 outcome int(round) double(n mean sd median q25 q75 min max)

mata:
void run_multi_perm(string scalar varname, real scalar end_use, real scalar random, real scalar at) {
    real matrix Y, W, draws
    real colvector z, a, g, u, idx
    real scalar n, K, total, j, k, truth, i, val
    Y = rowshape(st_data(., varname), st_nobs() / (end_use + 1))
    n = rows(Y)
    K = cols(Y)
    W = J(n, K, 0)
    if (random) {
        z = select(st_data(., "group0"), st_data(., "t") :== 0)
        a = z / sum(z) - (1 :- z) / sum(1 :- z)
        W = a * (J(1, at, -1 / at), J(1, K - at, 1 / (K - at)))
    }
    else {
        g = select(st_data(., "gg"), st_data(., "t") :== 0)
        total = 0
        for (j = 2; j <= K; j++) {
            z = g :== j
            if (!sum(z)) continue
            for (k = j; k <= K; k++) {
                u = (g :== 0) :| (g :> k)
                a = z :- u * sum(z) / sum(u)
                W[, k] = W[, k] + a
                W[, j - 1] = W[, j - 1] - a
                total = total + sum(z)
            }
        }
        W = W / total
    }
    truth = sum(Y :* W)
    draws = J(500, 3, .)
    for (i = 1; i <= 500; i++) {
        idx = jumble(1::n)
        val = sum(Y :* W[idx, ])
        draws[i, ] = (i, val, missing(val))
    }
    st_matrix("mdraws", draws)
    st_numscalar("__truth", truth)
}
end

* Post-awareness / conditional descriptive series (NEVER fills pre-awareness NA with 0)
foreach v in y_satisfaction y_public y_reach {
    capture confirm variable `v'
    if _rc continue
    forvalues r=0/`maxr' {
        quietly summarize `v' if t==`r', detail
        if r(N)>0 {
            frame post post_desc ("`v'") (`r') (r(N)) (r(mean)) (r(sd)) (r(p50)) (r(p25)) (r(p75)) (r(min)) (r(max))
        }
    }
}

foreach v in y_happiness trust_bp attitude_bp y_impact y_voice y_participation {
    capture confirm variable `v'
    if _rc continue
    preserve
    keep if t<=`last' & !missing(`v')
    quietly count
    if r(N)==0 {
        frame post multi_res ("`v'") (0) (0) (`last') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("no_obs")
        restore
        continue
    }
    * Keep only units with complete trajectory across 0..last for this outcome
    bysort id: gen byte __cnt=_N
    keep if __cnt==(`last'+1)
    drop __cnt
    quietly count if t==0
    local n_units=r(N)
    if `n_units'<10 {
        frame post multi_res ("`v'") (`=_N') (`n_units') (`last') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("too_few_units")
        restore
        continue
    }
    quietly summarize `v'
    if r(min)==r(max) {
        frame post multi_res ("`v'") (`=_N') (`n_units') (`last') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("zero_variance")
        restore
        continue
    }
    if !`random' {
        * Require valid g (not missing), drop tiny cohorts (<5), trim end_r with >=5 controls
        drop if missing(g)
        bysort g: gen __gn=_N/(`last'+1)
        drop if g>0 & __gn<5
        drop __gn
        local end_use=`last'
        quietly count if t==0 & (g==0 | g>`end_use')
        while `end_use'>0 & r(N)<5 {
            local --end_use
            quietly count if t==0 & (g==0 | g>`end_use')
        }
        keep if t<=`end_use'
        quietly count if t==0 & g>0 & g<=`end_use'
        local n_tr=r(N)
        quietly count if t==0
        local n_units=r(N)
        if `end_use'<`at' | `n_tr'<5 | `n_units'<10 {
            frame post multi_res ("`v'") (`=_N') (`n_units') (`end_use') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("no_support")
            restore
            continue
        }
        quietly summarize `v'
        if r(min)==r(max) {
            frame post multi_res ("`v'") (`=_N') (`n_units') (`end_use') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("zero_variance")
            restore
            continue
        }
        gen tt=t+1
        gen gg=cond(g>0 & g<=`end_use',g+1,0)
        local n_obs=_N
        capture noisily csdid `v', ivar(id) time(tt) gvar(gg) method(dr) notyet analytical pointwise
        local er=_rc
        if `er' {
            frame post multi_res ("`v'") (`n_obs') (`n_units') (`end_use') (.) (.) (.) (.) (.) (`er') (0) (0) (0) (.) (.) ("csdid_failed")
            restore
            continue
        }
        capture noisily estat simple
        local er=_rc
        if `er' {
            frame post multi_res ("`v'") (`n_obs') (`n_units') (`end_use') (.) (.) (.) (.) (.) (`er') (0) (0) (0) (.) (.) ("estat_failed")
            restore
            continue
        }
        matrix B=r(table)
        scalar __coef=B[1,1]
        scalar __se=B[2,1]
        scalar __p=B[4,1]
        scalar __lo=B[5,1]
        scalar __hi=B[6,1]
        if missing(__se) | __se<=1e-12 {
            scalar __se=.
            scalar __p=.
            scalar __lo=.
            scalar __hi=.
        }
    }
    else {
        local end_use=`last'
        quietly count if t==0 & group0==1
        local n_tr=r(N)
        quietly count if t==0 & group0==0
        local n_ct=r(N)
        if min(`n_tr',`n_ct')<5 {
            frame post multi_res ("`v'") (`=_N') (`n_units') (`end_use') (.) (.) (.) (.) (.) (2000) (0) (0) (0) (.) (.) ("no_support")
            restore
            continue
        }
        gen D=group0*post
        local n_obs=_N
        capture noisily reghdfe `v' D, absorb(id t) vce(cluster id)
        local er=_rc
        if `er' {
            frame post multi_res ("`v'") (`n_obs') (`n_units') (`end_use') (.) (.) (.) (.) (.) (`er') (0) (0) (0) (.) (.) ("reghdfe_failed")
            restore
            continue
        }
        capture quietly lincom D, level(95)
        if _rc {
            frame post multi_res ("`v'") (`n_obs') (`n_units') (`end_use') (.) (.) (.) (.) (.) (`=_rc') (0) (0) (0) (.) (.) ("lincom_failed")
            restore
            continue
        }
        scalar __coef=r(estimate)
        scalar __se=cond(missing(r(se))|r(se)<=1e-12,.,r(se))
        scalar __p=cond(missing(__se),.,r(p))
        scalar __lo=cond(missing(__se),.,r(lb))
        scalar __hi=cond(missing(__se),.,r(ub))
    }

    * Full 500 permutations in Mata (fixed seed 3321807, complete resident trajectories)
    sort id t
    set seed 3321807
    mata: run_multi_perm("`v'", `end_use', `random', `at')
    local pfail=0
    local pext=0
    local tol=1e-10*max(1,abs(__truth))
    forvalues i=1/500 {
        local est=mdraws[`i',2]
        local fl=mdraws[`i',3]
        if `fl' local ++pfail
        else if abs(`est')>=abs(__truth)-`tol' local ++pext
        frame post multi_perm ("`v'") (`i') (`est') (__truth) (`fl') (3321807)
    }
    scalar __pp=.
    local reason="ok"
    if missing(__coef) | `pfail'>0 {
        local reason="perm_or_coef_na"
    }
    else if abs(__coef-__truth)>=1e-6*max(1,abs(__coef)) {
        local reason="perm_mismatch"
    }
    else {
        scalar __pp=(`pext'+1)/501
    }
    frame post multi_res ("`v'") (`n_obs') (`n_units') (`end_use') (__coef) (__se) (__lo) (__hi) (__p) (0) (500) (`pfail') (`pext') (__pp) (__truth) ("`reason'")
    restore
}

foreach f in multi_res multi_perm post_desc {
    frame `f': ds, has(type numeric)
    if "`r(varlist)'"!="" frame `f': format `r(varlist)' %24.16g
}
frame multi_res: export delimited using multi_results.csv, replace datafmt
frame multi_perm: export delimited using multi_permutations.csv, replace datafmt
frame post_desc: export delimited using post_desc.csv, replace datafmt

file open mdone using multi_complete.txt, write replace
file write mdone "complete"
file close mdone
