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
local ok @OK@
foreach cmd in reghdfe csdid boottest ivreg2 estout esttab {
    capture noisily which `cmd'
}
import delimited using econ.csv, clear numericcols(_all) asdouble
isid id t
sort id t
frame create stats str24 variable double(n mean sd min q25 median q75 max treated control smd p)
frame create results str18 section str56 model str30 outcome str28 term str20 fe str16 cluster double(n groups coef se lo hi p r2 extra rc)
frame create tests str30 test double(stat df p rc)
foreach v of varlist out attitude_bp trust_bp y_satisfaction y_happiness received expressed completed digital_access peer_sensitivity cost_sensitivity verify_tendency {
    quietly summarize `v', detail
    local a " (r(N)) (r(mean)) (r(sd)) (r(min)) (r(p25)) (r(p50)) (r(p75)) (r(max))"
    scalar m1=.
    scalar m0=.
    scalar sm=.
    scalar wp=.
    if `random' {
        capture quietly ttest `v' if t==0, by(group0) unequal
        if !_rc {
            scalar m1=r(mu_2)
            scalar m0=r(mu_1)
            scalar sm=(m1-m0)/sqrt((r(sd_1)^2+r(sd_2)^2)/2)
            scalar wp=r(p)
        }
    }
    quietly summarize `v', detail
    frame post stats ("`v'") `a' (m1) (m0) (sm) (wp)
}
capture program drop emit
program define emit
    args rc section model out term fe cl extra
    if `rc' {
        frame post results ("`section'") ("`model'") ("`out'") ("`term'") ("`fe'") ("`cl'") (.) (.) (.) (.) (.) (.) (.) (.) (.) (`rc')
        exit
    }
    capture quietly lincom `term', level(95)
    local err=_rc
    if !`err' {
        if missing(r(estimate),r(se)) | r(se)<=1e-12 local err=498
    }
    if `err' {
        frame post results ("`section'") ("`model'") ("`out'") ("`term'") ("`fe'") ("`cl'") (e(N)) (e(N_clust)) (.) (.) (.) (.) (.) (.) (.) (`err')
        exit
    }
    if "`extra'"=="" local extra "."
    frame post results ("`section'") ("`model'") ("`out'") ("`term'") ("`fe'") ("`cl'") (e(N)) (e(N_clust)) (r(estimate)) (r(se)) (r(lb)) (r(ub)) (r(p)) (e(r2)) (`extra') (0)
end
capture program drop csfit
program define csfit
    args section model v
    capture noisily csdid `v', ivar(id) time(tt) gvar(gg) method(dr) notyet analytical pointwise
    local err=_rc
    if `err' {
        emit `err' `section' `model' `v' ATT pairs id
        exit
    }
    matrix A=e(attgt)
    local obs=e(N)
    quietly count if t==0
    local units=r(N)
    if "`model'"=="CS" {
        capture frame post tests ("cohort_pre") (e(wald_stat)) (e(wald_df)) (e(wald_pvalue)) (0)
        forvalues j=1/`=rowsof(A)' {
            local g=A[`j',1]-1
            local t=A[`j',2]-1
            local u=A[`j',6]+A[`j',8]
            scalar __flb=A[`j',4]
            scalar __flse=A[`j',5]
            if `t'!=`g'-1 {
                frame post results ("event") ("G`g' R`t'") ("out") ("ATTgt") ("pairs") ("id") (2*`u') (`u') (__flb) (cond(__flse>1e-12,__flse,.)) (cond(__flse>1e-12,__flb-invnormal(.975)*__flse,.)) (cond(__flse>1e-12,__flb+invnormal(.975)*__flse,.)) (cond(__flse>1e-12,2*normal(-abs(__flb/__flse)),.)) (.) (A[`j',8]) (cond(missing(__flb),498,0))
            }
        }
    }
    foreach a in simple event {
        if "`a'"=="event" & "`model'"!="CS" continue
        capture noisily estat `a'
        local err=_rc
        if `err' {
            emit `err' `section' `model' `v' `a' pairs id
            continue
        }
        matrix B=r(table)
        local cols : colnames B
        local j=0
        foreach key of local cols {
            local ++j
            local kind="`section'"
            if "`a'"=="event" local kind="event"
            frame post results ("`kind'") ("`model'") ("`v'") ("`key'") ("pairs") ("id") (`obs') (`units') (B[1,`j']) (B[2,`j']) (B[5,`j']) (B[6,`j']) (B[4,`j']) (.) (.) (cond(missing(B[1,`j']),498,0))
        }
    }
end

if `ok' {
    keep if keepid
    xtset id t
    gen tt=t+1
    gen gg=cond(g>0 & g<=`last',g+1,0)
    gen D=group0*post
    gen prebase=trust_bp if t==0
    by id: replace prebase=prebase[1]
    if `random' {
        capture noisily regress out D, vce(cluster comm)
        emit `=_rc' baseline pooled out D none comm
        capture noisily reghdfe out D, absorb(id) vce(cluster id)
        emit `=_rc' baseline unit out D id id
        capture noisily reghdfe out D, absorb(id t) vce(cluster comm)
        local er=_rc
        emit `er' baseline TWFE out D id+t comm
        if !`er' {
            capture quietly xtreg out D i.t, fe vce(cluster comm)
            local br=_rc
            if !`br' {
                capture noisily boottest D, reps(999) seed(3321807) nograph noci
                local br=_rc
            }
            if `br'==3499 {
                capture noisily run boot_local.do
                if !_rc {
                    capture noisily boottest D, reps(999) seed(3321807) nograph noci
                    local br=_rc
                }
            }
            if !`br' frame post tests ("wild_cluster") (.) (.) (r(p)) (0)
            else frame post tests ("wild_cluster") (.) (.) (.) (`br')
        }
        capture noisily reghdfe out D, absorb(id t) vce(cluster id)
        emit `=_rc' baseline ITT out D id+t id
        local terms ""
        local leads ""
        forvalues j=0/`last' {
            if `j'==`at'-1 continue
            gen evt`j'=group0*(t==`j')
            local terms "`terms' evt`j'"
            if `j'<`at'-1 local leads "`leads' evt`j'"
        }
        capture noisily xtreg out `terms' i.t, fe vce(cluster id)
        local err=_rc
        foreach term of local terms {
            emit `err' event dynamic out `term' id+t id
        }
        if !`err' & `at'>1 {
            capture noisily test `leads'
            local er=_rc
            if !`er' frame post tests ("pre_F") (r(F)) (r(df)) (r(p)) (0)
            else frame post tests ("pre_F") (.) (.) (.) (`er')
        }
        if `at'>1 {
            gen early=group0*(t==`at'-1)
            capture noisily reghdfe out early i.t if t<`at', absorb(id) vce(cluster id)
            emit `=_rc' robust early out early id+t id
        }
        capture noisily reghdfe seen D , absorb(id t) vce(cluster id)
        emit `=_rc' risk first_stage seen D id+t id
        capture noisily reghdfe out D i.t c.prebase#c.t, absorb(id) vce(cluster id)
        emit `=_rc' robust baseline_trend out D id+t id
    }
    else {
        csfit baseline CS out
    }
    foreach v in attitude_bp trust_bp y_happiness received expressed completed queued {
        local section=cond(inlist("`v'","attitude_bp","trust_bp","y_happiness"),"robust","channel")
        quietly summarize `v'
        if r(min)==r(max) | r(N)<_N {
            emit 2000 `section' `v' `v' D id+t id
            continue
        }
        if `random' {
            capture noisily reghdfe `v' D , absorb(id t) vce(cluster id)
            emit `=_rc' `section' `v' `v' D id+t id
        }
        else csfit `section' `v' `v'
    }
    foreach v in digital_access peer_sensitivity cost_sensitivity verify_tendency {
        quietly summarize `v' if t==0, detail
        if r(N)<10 | r(min)==r(max) continue
        local sd=r(sd)
        gen double center=`v'-r(mean)
        gen high=`v'>r(p50) if `v'<.
        if `random' {
            gen double DC=D*center
            capture noisily reghdfe out D DC i.t i.t#c.center, absorb(id) vce(cluster id)
            local er=_rc
            emit `er' moderation `v' out DC id+t id
            if !`er' {
                emit 0 moderation `v' out D id+t id
                emit 0 moderation `v' out D-`sd'*DC id+t id
                emit 0 moderation `v' out D+`sd'*DC id+t id
            }
            drop DC
        }
        local both=1
        forvalues k=0/1 {
            preserve
            keep if high==`k'
            local side=cond(`k',"high","low")
            if `random' {
                quietly count if group0 & t==0
                if min(r(N),_N/(`last'+1)-r(N))>=5 {
                    capture noisily reghdfe out D, absorb(id t) vce(cluster id)
                    emit `=_rc' subgroup `v'_`side' out D id+t id
                }
                else local both=0
            }
            else {
                quietly count if gg==0 & t==0
                local nc=r(N)
                quietly count if gg!=0 & t==0
                if min(r(N),`nc')>=5 csfit subgroup `v'_`side' out
            }
            restore
        }
        if `random' & `both' {
            gen diff=D*high
            capture noisily reghdfe out D diff i.t##i.high, absorb(id) vce(cluster id)
            emit `=_rc' subgroup `v'_diff out diff id+t id
            drop diff
        }
        drop center high
    }
}
foreach f in stats results tests {
    frame `f': ds, has(type numeric)
    frame `f': format `r(varlist)' %24.16g
    frame `f': export delimited using `f'.csv, replace datafmt
}

* Balanced-panel contrasts. Permute the complete cohort/assignment vector across
* fixed resident trajectories. No outcome or date is shuffled within a person.
if `ok' {
    sort id t
    set seed 3321807
    mata:
    Y=rowshape(st_data(.,"out"),st_nobs()/(`last'+1))
    assert(rows(Y)*cols(Y)==st_nobs())
    n=rows(Y)
    K=cols(Y)
    W=J(n,K,0)
    if (`random') {
        z=select(st_data(.,"group0"),st_data(.,"t"):==0)
        a=z/sum(z)-(1:-z)/sum(1:-z)
        W=a*(J(1,`at',-1/`at'),J(1,K-`at',1/(K-`at')))
    }
    else {
        g=select(st_data(.,"gg"),st_data(.,"t"):==0)
        total=0
        for(j=2;j<=K;j++){
            z=g:==j
            if (!sum(z)) continue
            for(k=j;k<=K;k++){
                u=(g:==0):|(g:>k)
                a=z:-u*sum(z)/sum(u)
                W[,k]=W[,k]+a
                W[,j-1]=W[,j-1]-a
                total=total+sum(z)
            }
        }
        W=W/total
    }
    truth=sum(Y:*W)
    draws=J(500,4,.)
    for(i=1;i<=500;i++){
        idx=jumble(1::n)
        value=sum(Y:*W[idx,])
        draws[i,]=(i,value,truth,missing(value))
    }
    st_matrix("draws",draws)
    end
    clear
    matrix colnames draws=attempt estimate observed failed
    svmat double draws, names(col)
    gen long rng_seed=3321807
    gen long draw_index=attempt
    gen byte randomized_design=`random'
    gen extreme=abs(estimate)>=abs(observed)-1e-10*max(1,abs(observed)) if !failed
    egen double tail=total(extreme)
    egen double failures=total(failed)
    gen double empirical_p=(tail+1)/501 if failures==0 & _N==500
    format estimate observed empirical_p %24.16g
    export delimited using permutations.csv, datafmt replace
}
file open done using complete.txt, write replace
file write done "complete"
file close done
