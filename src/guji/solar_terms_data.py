"""1900–2100 二十四节气民用历参考时刻压缩表（自动生成，勿手改）。

生成脚本：scripts/gen_solar_terms.py
天文来源：NASA JPL DE440s（1849–2150）+ Skyfield，真春分点太阳视黄经。
时间口径：1972 年及以后为 UTC；1972 年前为 UT1（GB/T 33661-2017
农历编算口径）。为便于压缩，表内整数是把该参考时刻按连续 Gregorian
民用历映射到 1970-01-01 历元后的秒数；1972 年前不是物理 POSIX 时间戳。
编码：按公历年与节气天文顺序排列，相邻差值 varint 后 zlib/base85。
运行时只使用 Python 标准库；Skyfield/numpy 不是生产依赖。
"""
from __future__ import annotations

import base64
import functools
import hashlib
import zlib
from datetime import datetime, timedelta

START_YEAR = 1900
END_YEAR = 2100
BASE_TS = -2208988800
TERM_ORDER = ('小寒', '大寒', '立春', '雨水', '惊蛰', '春分', '清明', '谷雨', '立夏', '小满', '芒种', '夏至', '小暑', '大暑', '立秋', '处暑', '白露', '秋分', '寒露', '霜降', '立冬', '小雪', '大雪', '冬至',)
RAW_SHA256 = "fa2f708a6d68554cc9aac7af84c6cba0c9783e91671769e1b4bac66dd0bff008"
EXPECTED_COUNT = 4824

_PACKED_B85 = (
    "c-keK<#r=ouY|ATT$H3OT~U}B9hxvRGcy`uCowa`4x58t_j}fw-<jUss;Z~d?b?d}+q6OFGnDt^vIpDdDOs$F0%~QEV<lqPmcxY1"
    "=4B)+L7Qw2Nr9Wg)x5Ew{vOCxN~>GgP=cp!uw6sW0zI$r@((jUte&NR<!aBXE>?NGP=fnX5tY!7xISddE`dIYczM5)ua?xuJ?)oM"
    "a1-67=ypMq5$?=z^aedW81duGG!2)l1&`WW;iEz^>`FE!{=772<k2c^!?Nh)(K`N}Qz;i2ODMUAg~fR1hwn?Mxr6g3`0m4QH(tz<"
    "t4MYGRcL_|#qw`kYU1*fm;JO9+)I2wo;~cZ;`ov>KG0SLEo@=33<unhHo}`3&fg%>jbqyNOi@v}in!FoDsTVs$G#XNQu-_VNm;i`"
    "-+=UbxviQn7M00POJ(HQ#>Wy&dSLVhytlCN3h941;zQ>QZIr4jui9GThawsO?|M#h(wLPot6UAsh?75SIjNn?NxLQF+{LD1?Z$%R"
    "N<UZT88-Uy!-Jo5G+d(MKJ~N6Q$<q0BjKpTKBYS;*?TGN7r&QJE7`HE()To3N$;C@UycthFq)v#4D;_W(2czTOiq$hyU#8)y2{Oe"
    "9NCl2h*W(`Ry)_d+ziUAn<s1ec|kS0=%tj3_ApV5Cq6J<f!_)}&tUGwA2%M%(tNQp`BZ*^lf`1+lKO-=ax$Hjj8*bOGUDQN4G%4-"
    "u!E|~=x7J8N^sMw&rh2b=3bzu7YDo;pP}wj)#6pYW$r4Jy*)8RrSV5zK4jc3#y-h;xw(>SmzC?D&MK&23%km(!wnV_d~46^9iF?f"
    "B7n71lq^%HE>*O`4}aXcD@Rco{*;BZ+}Y$~NUB}jP{+OV>cK^h5(@8OPcc6FVdV-|@1XV>4E?z7#)UZ=EK*lKbvMt3V##hwaa>Y4"
    ">CMQ(oiq-K#lsCXe6*yF?Bpw_=oUVe;+`84H_&eZ$17~~pv{LR(==D6THWekg{S_weqWj*68n+Lq?9_OY(S2E+*Qpj%j(!p_vKW%"
    "jVq;i;fBc@D6_!uEBx!h86S>MQ>s)QdQ|H&dkZDAErXAe$%#KBcUH*`OUTLJb-X*TdfoJ0LQi{GQ;aiyc)J9<4c4FFxDQ+0SUpFc"
    "B6aRl@dbV@lF4m}#iaXFW>Ru-FYN>J<YiA4|65VbcB-zTzb)*kz!^8}o1n=Ii*K;dg=aoIoS<B(Dsif|74H7k=cg*7Kd<Mc{5{CY"
    "pzL_Lzm^x4RGo`v%c*P+2TF0(2f=ITv_kwDX8+-n8_%Z6TBMdes$zkgi==%^4&oBcNqJ5-ZL&Ke&n~{N<D&&N=c0l#`q;(s679x9"
    "|1}tF;ChCSUTpMWeumbImEWU|7THoDt2^=;k?${=PRh1jLjBU}=iMrPSW(Ugdak6IEzFi<xf?PjI5mUi9Y(wH&yQo1^iZZIoXWDy"
    "#lQTtBcZS?d`eSF4({Y`NL+6IsN?=cm2lH;8QtvTR0)3g;qeM$HYk3Efj;bV<K8S47O4-f>YitFk<@O=-J^uEGL?~Oo30Ckhds3%"
    "TT(73tyWO+E{>LArx(s|pyd{fFL2j`wO;(0qNfto?N$@ZeDKF(d(sk-i68NQNZu|-{qpPMrz-AWQD!^MSJKfo&XnVy8@`S3WrprI"
    "nD5q~*XtxjN>$pWhL(A)K(=;dAtsi*bZ4a9CfCD~cXFbRcjncmo0>}La39Uu`~=|g3U2Qp`vevJSn9^&Im#8PcAv7&bD&5Dwq)&5"
    "PV#b;md<-w9+U$wo2zyIF=~ETNh8~6F2}GNT1@b4hORg0?#5{!HcrxBscLqr^JPx`u%`Eiu$X_uk(6GC91lu~pKELRVOi}tsk(v^"
    "J9tovSr4SHA!32f7Z~lqGY`h5$XKkxZuPam$6D@e>Aw0eFM~PB*ko%|=G<J}z^Mi0cGE{G-R<E{G1`3)z67roN}gb~7tJpGn4!rc"
    "HR@I21->tocg>$;a`YwZDcP_~Za{o~zOQD>s&d)MTSeI|9In6*7p$0cYn^$6=T2PrVRW2MN>ztLEiCiS51V$y8kYE%)TE^0L7$%$"
    "FE`fn*OD6WP<aJq_wlk6J$_ibhF2>@o?!DI4!ZE)G{p+klUohX>F0`VNb*ryb7IR%(k2fha^T^edQLB?B{!{A(9IsUmuU|gYHy&_"
    "3J1>+@4-$t&QH-)k?MD;*aG{1`EW<q>HD{wCgsT?z5zK6@N+fCS5=FH?yAVLjq??laD(3j7iM^PgPSfq_TkzDb(N}!LrpDl(Ju$L"
    "WjrGGy!54|?@oS)#pCA61|C^d9uIAm(cl4&l;C~<yjL)H2f-&e>C^A?&@9y!s#dS+nqzCBEN+N3CZ4RErltH&c86r!%eS?>v!Z^S"
    "G*U&QyZBv>C0@8Q!kh)_USX^o3%po4Nlhgx=TJRMJoUr9yYdhc&$k?W=)P(ikeFZ3o%K~!<f4TtI@v`>Id*$t*$5*Rh`&H_H(q(L"
    "W|DS`RjEsTFYxytKW>R5CS`eP&&sw<UPmPB;;sfxET}sVO_x!}0rr>RNC1|u;LWDbPpB84op>=rzXj^uqXy>LRw##>kHuu}Qwr0v"
    "_8?<}lJaq)nk!aS-cF_}+TX^z3Ve1$sdkgi5PpNRE}Zb;^EiE!s4Kg=UgEQF9^I8lNcz8JEh&|DDI1bCA5Ycs{jwTz(?NyKKh<TJ"
    "@<GQ93|k@g48<C6xY0UACxz<IrB3Jgx<GszGXE&GImu_`&nEYya_(VAgU(|U9y%$ff_;pY;I$8KuAspR|DK@#9}c^)bDACswf{@C"
    "F0kj1!`t#2k;!ivPRXl7P6wqY$mSZ3tSO6wma1uI8#gL2r*WMLI!q9Hg|1F~^WxGtwU(+bhx*m{=ZCX9QXG+rFUhCGdM{tYI!CQH"
    "=sY&!B~Lk>AK-5ZmIvVK3d(HongHuRTyo;pG&K~c8jpIK<=aBJ+0cDe(?y%cQFk&pB9~s?sOQ@i6>-x>73KFZu03}jq;KHSqU$2p"
    "rQr~^PmrTfwK>$v0{8y#^^VMkW&TI*lXB%0*Pz@4`J$E^*VUMdvejhX#mY)7^TN6b?#<Bu3XV?f^<cp`T@|TAyJ}hB&<}gIbl&*N"
    "%S2Y%?xl825*`jT^3amXda0qDiVpF#1OowB*UohZj|sTy#das=v>g1SN4J`pWqW~~ZOCLyYV(p!OaFrm4okq#!*x8lrVK7Rsiulu"
    "Ojh872dpNY6AItJ)`jC<bd8fkn`gV~TjZ@TuG*2UphPqu`w)*^;)Bv1;LkelSyLk(s;?%?K2}!XlMlv>Fn<djFL2h4lbX*@(s7}h"
    "cdGq4F8|~84f%`8c~)Aoa%Pj~QMvH&dm|f`)r60ZD`?;lU8T4kfYcSV+TcE+``DiYb5m4Opi128c#dO#JhCNK+Wq;IrIdv2az7}6"
    "0DsqT^}1Sg(n1YccQ9IsT^^V=L#-Jm-(ap2Z@lOpqnQ$weNdfCJoe2GJMt8gl`ow)dLAS>B+p(xtLLp{jREMof;JEEUm1=Cp#BEt"
    "Z7}i-wtqP4!uKiaFHm`nduMs0Kw|4s@hGQRS;|V>CS{{i;N?+G@5|~y^RY_0+ShwQkso?*Abktf&(Ph2LoS?{q@qIg;ZURVy!pd}"
    "+cFxKoo{g`<-jTFK{15bQp<^TRp6rW8j9~=btUHAFm3{~2_|0QuLJEKyc(m$VvV&_^&&U@@bR`BMdbWb=Cr<ZFRoFsdO6?7HOp$m"
    "N4Movafk;cXb3>!627gFkHhvq+;QkSo%tiTTaC|hXQ6CuNav$ibMl^%^Lv>bkzqey)^q2Yy3l;1ntJ!}umVTDaAt&*8QNdqs}oz@"
    "_%lYYh06D!dbD}|;))%q4axPlq(0=uAuofn5@dfJpRTKV4;|Og%0A9kYQ_bPCK$B9&<nUa(d$C%82L4w+EvG#o`cy9*^P=XCwEzS"
    "zmwN7-REDM_;^`$`su2Is*liGitRzTyMj|2lqF#3AG++=G)48l^ygHIGu-pX*Bi1Gm5xt|rlrIowqdyra-@!**VUzqTs73Si>^vs"
    "@xY%6TFel9h2BmKc(8Mf48`i{UL_a!>60VdavYT7FX>3ikzFc>r7XZh4g9{Umc4YO`SStJm!riGrW-I=Vfz_+dvMl;3zO7UpjMpf"
    "XNEt2xqV%-QORcXys+4$U`$rMJlMp}6_xSn`DH)EnsOWt!0|PVSizEj(jMG$VEH6<YkGGm`z&AoaAH$7!ZP+HuSxlK$l#D1g?PS>"
    "OE*=mn+ogbXBVwiX!Agi8P5KjpXv@Q^<c{=-4rR)y?W5j^`+;s_IJ9zWG*d750W2|4IkSYxkckcA5~P+(;+sLVPOyku3^Fkfdo|i"
    "!*z$=o34LpR@21{_ZP_Zx-|Zm7sjkq-OK!_-22$5<;AM9d8n+Kj`nf10;4|IGs4;}d_6-;H?F(zbet{<l>0&1wCDcC(Jjdb_57;U"
    "?z2-mhvYoO(K^1`P!2Z@)zZTr{#N3Z7hX)@HABZMOmyOd8ym;ypis3usE0Z3)N*iBh9c6Jm)fj&@1<v4&V1}`<|XYu`zfyZ&k^>P"
    ";&TA<mr!bhr8s<P&&!U6Da!uPq)S!Ku<ws^>(Zv>a$Y<c*|f{=h**QX*1$6xs?|fawKTYgTa}tH;nN5a6ZF1-qXP%sm>s2#B9*&W"
    "CktHl#YH<}3rg>|R3+ucq5IE%kjER?v#uOo+NdG>0cI+&#}D&H_^`n2Gjw#J&xwuW<ou%xyQ-Ykxi_*dfvAMD;>gPUon*%3#mg(r"
    "T)e8L17xhC{$m^~$EzUBUF&)e#NneGgAX_|K_x#_;ZS$eeDK5j8`2w*w@;nNhMW=|mhLcL)U#_-rQBqx)A?|)TIU~^8ImSge}#+z"
    "58e20gmyGeu&IrCF8SoPZK)55<4Xc5`Lj#)sB8qdy@^ZL)Q^vrs>pwc#pQSzfUj%tSYh%BMtaciz_LkN`K7!=?M<`em)F;%E~ba_"
    "Lssl}Vj7dAkIhZox~5`2TCS#^LoC;F#}Bp}_`QX|6YO+jofDtNsqK$452|67XTP{%Q}%+A{1oShR6C`6NP5CNR?kga>P*Y8dRpJd"
    "?P~OT;nEECW@vkb<_;Woqi2LV3RU1vIp;Y3$%mT~4asU=?$VOEm#HzmH(8sxYgJtZsIZF0k8!&U?Li1!L6;47;xMJ1>jCR0>Gzwa"
    "ovLA)C;zmZlEs*;<fJ1jLl1htI0$fQBVTKN=%v>hJx@)QIN*bN6Es^O{|xJ$I!AqtlC3};+^b)W$3D4gTb6^;^DUVVX?5y*w&oD;"
    "*Ym`N@_MMLmfrU9r4sLby4ZIuaP$I}PP}ko-58Y>sImuDJIjOL{I;&|qq=gk_5V5@mjxdewD8x8G6m?Xk~)rYrVO`(aPl8V^~9m8"
    "2bUhuH9@=IwBk^~DSrClxpfIfB$F3IMsf~mAC<i@7dCS9mU{M(v5o?JcwU804;-7I)ueO6j6uJif)Sm2(>66T&xt&*Y>O+X^Wk_("
    "+MSXek=76|H1Y4c`sb&T8ag?|k8(WlL;f0`E#OT+Wf#_KeyBb7U%Iv{|1>xJ^7oo_#N<9JlR2rrm)N)r`FXU3O>4><pvP+ZJJRRp"
    "HvrGqx<3~sAkl^P2TYEU_nT%O)W|g7esRZ!W~37Tl&X~6I^|$k3=y8w^uDdOy|mdt-3NGEgY7=(u|V1c1+P$H(DVIyhys6fYE?J0"
    "{FCGDO?eE;#iv}S<=HODF)0o5LW_2tswb#(Z{!$F<@goU_geKf_>F^8>lY6g8>iB5(s<r7$v&+Qu1Y+rn`%W)CLd&dT-t)X)68=l"
    "YSvHvwKR8#yOnt8hYKTA-$L^<)OP87*gHmzf7E}k%4Yc`&#jwUag+Kl+5eC&r#udcH_Y1&Y}rx?FRj$m=>eWpqs0eDW_U3}@hjYQ"
    ";FAmUBh+1>Ztqm<ET4a}UwiH$`N~RJMq2NsdR!W{-qgYqYicw^$JO+8g4gBv5Q3^}Sg}EQ9J1Z$zsJrAGJjF2Lxul4SI3$pBeIdx"
    "_Z!=GIT@9k5NH0IpD7=W*OT!8cdBvQ2Q_AxHABe@#0}_lVs@Bb{>W%kTXVdf=dx`X3d-8ITqb4hKOfr<aepH_H`JMrrfO;X5FaY_"
    "eciheDsExs8N8iX>BRCeI{c;12lY11;cu>5mxZXjWTibP?f3FMF0VdbZQ<~$$^_`Uigu6jq#V<l-mhWN1~m!z?Z%@AbdFQ;H$@&)"
    ";}rjX>2p{W)^+iol4+-`k4SffGY#CcttPzmRZr%9{H@mWD_{nj39>KHZNL*3whU8Kfx5J+{4Ag4IJqg!K|S9yDfx8B-k2<exTl2;"
    "8|pnk#WnPPglFZr8-TuR*t~_iIE;0n^8vrd=<J&Y>}qI=JwKWcOJhvjSqbK(`#~-yq$tR_79QSEj{(Zn(BcsuS75{sZ`WY8KsFAm"
    "o%r>DAEUJTLs$2zc7~&${Jf#-bnr`dlTzlAtzj`o_`N~n2UX{z^9H&;z}f$Fac9<fb@Bz=?Reuv`w-Rsk=?3NGd!Eud2A*mXL;$&"
    "Nd7@C$Hfxh-Bw;-S1%!&siCD)Y}Pm-1U=XAWrd?huy^6s9nOr=W1d<cRPh8mzPWN$2BW%<X`}dRm+-h4!d%+Ids`~!r@ngf9%5BB"
    "4rzI6f>$%-p5ViPwGLbwCf5(0SXGC{EjeD^)C^hLzvVV5cP_ac5qpGto49&g88m&>)7l|ss<71$mnQf%>-)pG4s3Sf%m@wsQth1@"
    "p60bro>`N{u<UF8lNIy5Tuw+`fLq%%pHwAb>Z_rSQ!K4OZwTi9o1f}9>~~}LJ=TrW(I@pksFevm`Qoxw35TREC%-A_bI9nZj70dN"
    "i6?f{x}UZh>E;ldYw_I&#TF<w>%0+c$3Z6!4^c$(!&{Y^;e#wsZpx2e+P=h?ls>1dj%sy-pPKn)Qw;{Gzm6Qo_*RLHL8vvt%q`p|"
    "puZC%57<3Qjo&nXuY!}@_s!N-8IH<KRt|Dvzn9R2Oa=I=l^?Zph3K<}nojVi0>eR=xq%HUe8=^@MArlU8>6=`TDe!9Q*8d^&UJYW"
    "%D|`ozQFC2<ghp*dS3i)t3n@r{x?6xwYckp3k$TFVNlCu0}i<GYKR8^==oN;XZSD6TF)&AO6jKzr1gDf_qfD^ywb|E8_FD_SPi|L"
    "=$zRaf{km~u|h>0_PVhDUZ0=iPilHlgA;uI&Hfb`kIJ=HPIEGCm;8j}Lww%K%UfzONa;Fq9${-0KKSAH2L8;jnSiDa%sycG2>pH2"
    "xlP5Uxj)Zso6-=JhHv>uN}XHmBk~aCl_uWYQS*MfZ=k6|OjYBW4-zK0FzH-(*^UnmydR=|jeo4FY=+<S>|56WOtLwB4-kHkr~h;s"
    "XyfJ$^%kal4V9naZUqj6Vd7fnjj=~K@4^=wK95pio|f*_z&JmA@zsh{M068-)Ogh)HRG}#;o25n-%-v0T{V*D2s>->*$*)@T$y3#"
    "8Jz9-WXID%%6-$JMGZ~!bw=|~@%knA-yX8UEmdPO8|AJRwr;ETAl=r}z%l+-;ZXoeO>k|2`6p=Wz$QE14%62cE!$M@BoBRZ%c_({"
    "WF;%tIXQTcnkm@{@<uzmH<UX}1GO}Aina<|4Z+<tM6A#l2fsEy_c%1B>tf(uZA|dQCl9U4eNdb^8A?g7Qz}MfCCc_DUf5L@KMgn0"
    "-67g*G3<kN3&c!t`2rj5xa`ExAnpB9%Ay))IGo|`4Y}}3$)~&}_4~6lCe>j+Y2|?}H5aDWI=Vd7`^A{1(;Eoh!oN7wc4F=h-6K@}"
    "N%lMSI?jh*Jh~#`h~DFNa<cv)W0TSn;>$KRY^ka+b=Ony1h1;l7=&UYjNXDf4p$wxaF0*JRQN@mHuW*dwRyI$OIJ|(zT`J45tkf|"
    "h$G4sP5ic_n*DU%NSlY)T8j}Mv{)c+g7Fs^ZpSYN-V9Rehx%{T*)&(>*tRa-pe*ENEh8qo>`aI+$R}+Y=d0^5m1}%>iuYQ74}<R-"
    "mTmCz2#zl7xWoHV3gjqprxwS!{EL^DB^{QAtgL1wZkNdk>5TAkD;suHK+{D7^&Mk<4VDJr%A}9b(vz;!zXxm^qK<DWyj6QsY|Ze`"
    "x~%)<?n{D6Id{v~s9eT)tcCk_RcDaO8p(fz&T1U<L#+uuwCeo?%k5Zg$BrSI`KBqWDxTuiJb$jrWLOGv@-HXF+VxCHb%>`7yuPUl"
    "qm-<rjWdi?U@indSFmISdkg}dxMIWMQF_nO%bn^U=kO<AtmxdL{gD%m=N&RUrq9n;Gskw-Pk{cK=<5iF>d@|oHH*Fqus=hf4TE;v"
    "8=!}8Iy0;E6u+mraYIJ@QvN0Rq||6RI3}_G?oW1GEre;efvl%^tmRG!oJN?qg~Ej1o3eKp9-_rOty<Oh7~Aq3T-J3_oz+)%4R(2-"
    "k{7MN8~A8TnIqI%Pi1E~Ql;mG`3466(}m{GGj~`#LNj?vTUBhF?{n-~mHMDmead-C(k}6hN;0PN;nJS!3sAI)z7O%W79ao9#kC1m"
    "Uf`=upP!0B^8L_&MfFVcS%zoUr8FRWd1*?^ibEPFWFpLlcHY@i4-rb%(ft|bD{(OlV>b}B!p9@HJF)Bz9V2v;qtZK7ImR2G>|K(}"
    "u(W36GAqdkX`0kIv$~z<chpOm_8V#86pw1q8-ytn1S~L@fOP}z-J@ZM?mwyJRt-(^cZQqS#q8Jj64s>bx#eP1@-h8+8TM3HkS?02"
    "{uqyH(d7rnfBm%K89Z$`ZO4}Z>i?#IMb%7kb&e0#WGSS-A9QNH(k|swvK-=01MhCC>L?Y|(fb*;YP~6}?^_HuXnusAE?l%>*C=)7"
    "X!%Yxj`77OA1%vpSkAP5nvqk7T#rjbl>b_IXjknAsk@0fk8!US%K|!Vn9VTv3|H-VV8@n0>eH^rtoo<;GR+U`^6ry~F9|25%Pj|E"
    "vJ~SpEqAmz4ADX(ot@xgHTnbKF+x!5rwK5(<Mus14pR3g-QB9dIHz+wydtY%S<6a8Ue~*QTDHRM?cl#H^&6$OdWxUnQ6)M;(0C2z"
    "TNsPMQ3u+s=o+TR9F5vk(KuVQUa%@%A^m-vB`sc;q{d|OkzE=e?yLDAd78<4gkyF1;e#U0e~kKlK54~KJ0A7Z{5MsZm1Bz2X-=+7"
    "$S>YceLtUe>inFJ@I*Ve?5K(;oi$L=IgVB1NEphD@T&RYBRm_h#)d;fG?AsittuJivOLc($zfR5Gvdn0f?YyWTAcBdfsc38Wt1)("
    "sq`E-YOpm786!AvVKNRD1K!&3YLMD;)MQcCF>cIo+p6sQ<>*ruQqtj(z?dw?xvZ7F`|3GJsb-ou#?v}9`*mHMnBedkK3lQRjvM`S"
    "@kRG0RWr%9H2YR%ARykHoMy!0kgh3ditu0u&u^>I812`S{TvIcFd2rYYsg!n_7UznvC4+aBeb5SS(}QC=sxCOl=YAV({h!OIlG)q"
    "$Zv$d+xTx+Wy93ctaI;oEuIAR{xxZVu_ry3D;}_DkQ|@1Wmf(PE=X%VOLAVB{FH|eNx9^9R7xLts+CLj)oPeb%`|+9Wp(;qbj}Rx"
    "X820LZW~_SW9tAld{W-5!s9%f<&_nw3+cJ6^~xE$luk=Sm|Y#5-%_C%-PP031+G-#Oay+eA#H`57?gKnyA_XyDV?D=t2!9v{XB=3"
    "<t!u%IqAuW*QxIl)?@su_3k}o3(|fwO&;TU9j5$nYJnm%oIk@(8xGkq+E39hGMQ9zlFQS)vo7C0sr%BuD@eLzZCnaseBH+R9aR~j"
    "(niXhVyqe$L-1sT;ahmtxXyqRclb6)BRQ(RRfnV8uJ!IE4di4aBWaB{?Bbi&^Q*d(XLr;|jN%Qnc8;yp*b#<}8wlJ&%_Ed{VAP7s"
    "Lv)#??pswm#@$&y(DW6Mzr4<wT^_j~m#PG(TiJD>Rzh^$qVL(x>M-U5pBeg$aQFn)7TkNl<38H?qJER|PV!M&?}K##eg8a?kvf+&"
    "PRU)AFFQE7qara1G*IpweO0&}hWItuZ(%N`>!QMn#v!t1sN1SeM|dpHB}+0Bmf?(!c0RkzOi6o`qXyj%Ls1%QrmAy%u0>x+ho6WA"
    "d~uj*$B+%12B;@Tc9V*X@mq>FSLM<t(N9SxW!fWeV-k*YeH+^jlrKz`tvZj5)?+pRqZW8H!ORm3wc^-44)oDvp016mWSo1`Jh>wA"
    "fDCA%oRbo#)XqpvlsmilXh)UB>8gRMFEL(){s@%aK#2{OWAM^}SGSlRB2SuLG@c*kgB-suN@qy^GLp*3h*KITrTUSV+Bvwd3L>=J"
    "LVqV1s>5Ia$}RdU9`h3%w_(cz+BBVhQlm+oOmIbtyVm61D;u9OmXrav6pzdCBNw;x^u8*JlC_zfXPBwQ%@9;*FmHjr1eCVp_#L(k"
    "&|r?%%xZ6xEg9}xlKr53r}bW0Y8T72?mvH>9Nke9aSAlj)g?C6U`Z67ZXj%hi<rJY+_}ZCL3&S9%%WCC^!X`S7HdGRG&oF4iCY5W"
    "y8qO*vHL(3g=wahW==3tk4*tcSzy!zRnPF<f<0P)@1^Tcsy3>p3I3O2%bNW9<nU8^)8cSR$)xmZd127=qBKU^jdXpEZ`F7fhG8RQ"
    "Zz1{!Q3Dp)@N<w78Tz)U@)7>d^4Ox>gv689_haLBDVvs?h(3qoyJ{(>=hxLaMrv>^3<Vn3-9m31E(|zp!@)s1%hIM<J&bZknwwU{"
    ";**!WRHUTaBkkidmf)E-o;p-lVcKrh^GlnbxF6~)dW4NW!A=Vr@6p#wKY400s`xmcrMPxgp8b-~>8KfXif3BNV?5o(d%J2pPCboO"
    "bcu;7ERVqQHAHV=D+-4O3|jPajil-FR@sI*|KI%7hQ*ta->f7YGBqWh7{?84+gICBnrflGGn}u(y`T<tvu1dT!%r&~+~HRrS#uOM"
    "s@ZWKPU(A+5uY@F>AG0*$bi-><NVjgz5|tuP(v%7o?%}-mWK3~UmIqfTl!kjZ^KBh?(=0vRXNJ(6q}diJs{0lS<_I{A-)+IiE>jn"
    "ukWhi1bsKs>=oA5ped?zUAYZPVvsiAoCP}vsVPMfvzi^^s|=4X%5Ok|S$WDxzgrTMGMwOM1Dg-kR)nIhRDX(|dj0+Bo(0xSu<-<+"
    "EjV|Nre4~~Q`e0;8RyIg->-_ptLLD`hhJ{#nv~r*&v)?8zIuz%O*1{7V_Pj|Ly$1SodrH0VYD5~Y`8K&@r<sE*J0kt@Y8~<2Bj-4"
    "g*j=oOL|&LqP*9|{d+1Nr;cWdT%w^CpCYhhgdr<rVz6pJ<1PLT&|{hw&8lgHm$f`yl9W$>&p4RUd%@MX+$40)yf{)X5$b8D+$k0`"
    "Vl)7aw~#c#+!OekF?EMa|EN4qmTNUM&I3vQw<;l@oad!6BPTA&OzGTP)WsKj>LO0JP2{}9%^G}+z{d@=SYbK_4F-%`Fg`%`6t!7Y"
    "aEMb`u3eOLNCq-u%jw)ZJ1vG7zjScfzPgOjTQi-XV@Dm9hxPgSvgkc-upO6dy8mou>BFd^qg<Y1o0g|Ox%$*~@#GQXxI`0N)6T9#"
    "bseGCR!X1Zdp%AC;l`r#YWovBwcynq4)ju!#x2_O8f9yef0xAQm#hEY?@T-8ZARzAr*2-{Q@;tC)pUA=uhlpnh0+^1w8Cl>4h&dm"
    "!TLeUC#lGy%7(Zs%dQ162c_V@zjLYi#<Vmg*wMkcLsc20x;7d)!~J^91mMsN-6lxIVWR~DHvM{rb7Z(te`8#q)cZxktM83BQu5-F"
    ")P#5v+|$9vLsjrd%dM2v@~aN7Li+bVr)DUP!%8cjS<%o(;~Cm9s>Co4rFm{q%7apwk@=jw*~K{{YufyD^VXiKd7{l`>b%CSTC9t~"
    "mJy0=&=rGe1D0B_eSnNfS~IE7K`u?RVNvgun%FNiUUlpJqU%ZTP4&m>EJ~JkT0X;tMjQyj)-4Q}VEGAL&A51nw>|WgrPeF;JIcrJ"
    "yt5+9UP<L;CoO5W6imx&oHx37{Xjj&>8F|YFLAOKM<Z}<g#BCijKO?64%}j*pYBr>G^yGl9?J0NyuO#{Ps?^rzU?wMBXcqKb@9!<"
    "a>S{(g$6D$SBsSqs5a?)+RaBeZO2k8ru(TpLlq|VPxI#_r<cU8-RHbKB&EkAmT?(+Vrx5BAFIPC-L#YI3?~}#I0$36`X>QR|DCJz"
    "4zoR!$kOALIvwSi5AI%;R-Z(&`bZx+C8?b&#+Gg#*;mI;WNxP8YwW1Sni%A7z-9$w6h7K<*NjC2RGy@7lWG{`(+sEPB@&dDjJ{$$"
    "bjsDVRK|I!liLne)gwh($#RaT_4?lC+zcn$zc}=^VnE}lUJ7R@eXX`fIrPDi6}j_D>6gyo^Io}{kmV;nG;q(6s*X`r8`YfSO+6Ne"
    "^pE`v+P?(+wBV)<$9gH6q52zDG{U|lpDjw#FUJ}EJI`B(w9ZOXj5~YyZciONQCTzfU8B7QzoPJP16eCrqOfH^iy7Ajs5wb4lWG~{"
    "ximK{NMS%KwE4-%v|BExWc!IT9ei`FY%y}QljjWG4fqy-P79nGp&$Xx%{XGitsYv)Qva38jPmt6$5y1@E7nixOiQy@o~PvUi7j2c"
    "bflUS<ZY#`OI)qP)i4B%`l^2?2JNkQYr$|YZKi0>sJ4dqF3q+DeQ%RbOHE$39I`trff$eXaOHuzd?I@bRa|3v9gap}&8YM0OBBA_"
    "&}GJKpRS7)qnaM#?i7D6O4KLCd1*~cz$2xTVtD4TfjdvsZj4?Gx{n<+VWY-BRv6Rz@)Nu?>F4V0rlkzIF4WuzpT2SRvUGd(TsCB6"
    "*DdQa@)zfs9&R{PHP2MuO37=SuEU`id>G->3Wk{Ohbw0E_EF~tbsCkspFdK3FekM^Sx!qXC)ZBdo)u@D!`+-ZR1*nmZli@uT&zb&"
    "Sm&{03q&5_uNB?5_}EL+X^LK}+hK0`;EyGF^GG}|MJd_y%Fl$vo_W24=T219BlQ|6c#Z>&SQgSh)-sv&J$6M4-r2D2A0;znzfxr*"
    "T=u~$i&Ey3Q7tUAYUvQ$j6B6S*2CF-m3gMa7E0XcI<0zy2`#^Da216%12&lPL+iO8G^puxfd8era9-*I@{ksHMv_j+P04P81D(8j"
    "tg7PFWuW~F+;2p42;3HUHNi_9Le02t#e*K|)OhStJ&kbJJ9n<gqZSjNvX_!+uY@Kg`NZ3uTz0Hx;*@Bk_DlS($DJ_jnjvI{-$w|x"
    ";N>j_|4|}ExodSk!~-b~EJ!$@zf5_~iPa(2S=o#6Mh}nftNSMkH`DYrF4p2_6grIh_p7f_C^6ub8GZd!n4}k@8W`k*ls<>Oe)-Ny"
    "GA*MXDVWmdXQPAbPSjD1W(<122sGkO5N2;7Wdu(Go|<sjhO6Clogwdqx*Fk*H(u2GphqtM``yI3M=EDz{fUQqcwfu+CwgwB!fRZp"
    "!-ohg8NqA;TNKV(anOu6y>#_KcQ<NofFmg`o|oyMn9_2Qmoujv&&h3^d;aP9_4Y(Rt#p2c#yYHzz^W0NEN~Qs&Q_c;V}CDgCF%28"
    "9S(6(k~fy5*eB_{RHmiCC&5Xvy>MA4ADt@eBkgoh#RVFgFc5^oTm93Nk2o|mVXqY<U38G9gA27k%%(T4(t3ecp0aYEkz<!M&B|7s"
    "=l*fmq1t<)lUABEqEpkwBiM}aW`+JJ<lFGuh+n;AdZT|gYPFAlk{p_q!GKJsr6(r?E@_{YmM1Rj;ry}sOwgo(a+f&TsOv)WpGz~m"
    "KSDtZzFDxUhYC}ay-;gI{PoIHOY-fOnorr%eAOrWQ&RlOM_s&gs#+5CVW7!NoNC115DfjdH=c>ZPBU6>v7v`9Q}lkRN{2Z2&b15T"
    "(Re;B@vKy7J#J21k6hc!xdRn{q5f9tFzWpC8-q5Z?yGH4xYzQ+gob{yz0-(M-Su;6iXZ1B>yxI8UY*LdzB47|&s^Na6{pG+r<V@u"
    "xWuw%EDh`B;@G77ytxU>t?2HeZmkcVtG!|Fdu6|NpWU*Qm$8&2Jn}asL(d%Q=IRsG_)Mh+%^5J*fNN15!u=LV#lWxi3p1Afqsb3?"
    "(ek~Y2b1idlZ}9^rDZHH-A-}LNkyE!|9JIKC7<b|mD+Fcrw*%Q@T2jD75o}Uwc(QqgS}M$L9f@!Gr(^j9A1!apTu%<o|a3m3{8po"
    "h5vQ(`Kda7By$J-p5twko?nSueU+U{fWHYFY*^4uA8GnIS8Kz(^~z;S((94ooVe2Z0bMiVPVm4#9y(GzFI3w`?i)<i;c-ld-cc*W"
    "qTp=9s0n|1Y2}@|Z&a|4!%04vm7aivQu<G3f=(HnlT?CF|8e42Ej?4Zo!+l-r~%6&@L+-)GmOTdr3G)y=<K0EjSsI>-4NHlbIX#r"
    "JyQNDiIfC<;+&F?S9W%>>r9O#$k0hWm)P5cqair3z`hX*;}C7cwp%>uqLUN_E>viU=ihm4QTBY&m(};HJudk-C&oA*_p;+q9lTOj"
    "<3l4_>u~;2pC79g_9JlDhP_67>7|Z08op7x|LJ0APKpCM%s*ts;Fi-FX?*6BZmv01&k22g`mXS^3DaTNxP?mde|x_sytZI#7tJIo"
    "d!}N8y!4{ypjQ9$d2ys<%_kSr(*MehJ^X&EDxYbwgJ!NV(unSeu8SA5{(kvN>lbF+?k2+reO#!+e(rnckvS>%>u}hfmmjA@=cOaT"
    "JAJ%*q%L1+w2j7$Xs^TT7#KAFv4ST8TWxr6#M@r-ywUBos_f^R56;d>l}|de@|u<pk4#QW%_}FmIC!Qy6ZG7v>ta|7h!EV}Lc|EI"
    "2`JX)$BOk`^qr#ObG@g`yzt$kWL(mh)4!9+YkhE9QcpbikK0dF=7oj~bZEqA1BPPy_u)6UQ2ZZnOq;O!ANk*C`$~27@zDpD%*vTx"
    "I#c>j$$lJiH7BhJ-tOg-WA*hyjRtzX!G{K&qe3RgSad$TZozUBuJw@NolY-R^#CW|*tj6?9_h+Uby~K3;+~TCS6=O6?SiWkl<TCK"
    "OI&N#_fhd%{U>sNad0)_<}KPfsXaxl=c;#zk6(FkQNBIm%1R_74Q_dvmCXc?_Hy%)>UyQ>HnM7?QisEj@ITUazd`"
)


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("corrupt solar-term varint")


@functools.lru_cache(maxsize=1)
def civil_seconds_table() -> tuple[int, ...]:
    """解包全部节气民用历参考历元秒；进程内只解码一次。"""
    raw = zlib.decompress(base64.b85decode(_PACKED_B85))
    if hashlib.sha256(raw).hexdigest() != RAW_SHA256:
        raise ValueError("corrupt solar-term table digest")
    values: list[int] = []
    pos = 0
    prev = BASE_TS
    while pos < len(raw):
        delta, pos = _read_varint(raw, pos)
        prev += delta
        values.append(prev)
    if len(values) != EXPECTED_COUNT:
        raise ValueError("corrupt solar-term table length")
    return tuple(values)


def civil_second(year: int, name: str) -> int:
    """1900–2100 域内某节气的民用历参考历元秒。"""
    if not START_YEAR <= year <= END_YEAR:
        raise KeyError((year, name))
    term_index = TERM_ORDER.index(name)
    index = (year - START_YEAR) * len(TERM_ORDER) + term_index
    return civil_seconds_table()[index]


def civil_datetime(year: int, name: str) -> datetime:
    """1900–2100 域内某节气的 naive 参考时刻 datetime（秒级）。"""
    return datetime(1970, 1, 1) + timedelta(seconds=civil_second(year, name))
