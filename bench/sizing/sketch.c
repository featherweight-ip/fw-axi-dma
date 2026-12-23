/* Sizing sketch, hand written, NOT generated. Same workload as rtl/top.sv: N copy channels, M RAMs with one read and one
   write port each (1 beat/cycle, FIFO arbitration), 4 KB descriptors, 16-beat AXI bursts, real data moved, on rt-core.
   K = beats per channel item (1 = beat level, 16 = burst level). W = beat type. */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "zsp_timebase.h"
#ifndef K
#define K 16
#endif
#ifndef W
#define W uint32_t
#endif
#ifndef N
#define N 8
#endif
#ifndef M
#define M 4
#endif
#ifndef GAP
#define GAP 0
#endif
#define LEN 4096
#define SB ((int)sizeof(W))
#define SLOT (65536/(2*N))
typedef struct{uint32_t addr;int beats,ch;}req_t;
typedef struct{W d[K];uint8_t keep[K];uint32_t addr;int n,ch,last,blast;}dat_t;
#define Q(T,D) struct{T q[D];unsigned w,r;zsp_thread_t*gw,*pw;}
typedef Q(req_t,64) rq_t; typedef Q(dat_t,16) dq_t; typedef Q(int,64) iq_t;
#define DEPTH(c) (sizeof((c).q)/sizeof((c).q[0]))
#define ROOM(c) ((c).w-(c).r<DEPTH(c))
#define HAS(c) ((c).w!=(c).r)
#define WAKE(p) do{if(p){zsp_thread_t*_t=p;p=0;zsp_timebase_schedule(tb,_t);}}while(0)
#define BLOCK(slot) do{slot=thread;thread->flags|=ZSP_THREAD_FLAGS_BLOCKED;return ret;}while(0)
#define AW_ROOM(c) ret->idx=__LINE__;case __LINE__:if(!ROOM(c))BLOCK((c).pw)
#define AW_HAS(c) ret->idx=__LINE__;case __LINE__:if(!HAS(c))BLOCK((c).gw)
#define PUT(c) do{(c).w++;WAKE((c).gw);}while(0)
#define POP(c) do{(c).r++;WAKE((c).pw);}while(0)
#define AT(c,x) (c).q[(c).x%DEPTH(c)]
#define DELAY(n) ret->idx=__LINE__;if(zsp_timebase_wait(thread,ZSP_TIME_NS(n)))return ret;/*fall*/case __LINE__:
static uint8_t ram[M][65536];
static rq_t arq[M];static dq_t wq[M],rq[N],ax[N];static iq_t bq[N];
static uint64_t done,resumes;
#define TASK(nm,LOC) static zsp_frame_t*nm(zsp_timebase_t*tb,zsp_thread_t*thread,int idx,va_list*args){\
 typedef struct{int id;LOC}L;zsp_frame_t*ret=thread->leaf;resumes++;\
 if(!idx){ret=zsp_timebase_alloc_frame(thread,sizeof(L),nm);memset(zsp_frame_locals(ret,L),0,sizeof(L));zsp_frame_locals(ret,L)->id=va_arg(*args,int);\
  ret->idx=1;return ret;}\
 L*l=zsp_frame_locals(ret,L);switch(idx){case 1:
#define END }return ret;}
TASK(rd_ram,int i;)
 for(;;){AW_HAS(arq[l->id]);
  for(l->i=0;l->i<AT(arq[l->id],r).beats;){
   AW_ROOM(rq[AT(arq[l->id],r).ch]);
   {req_t*q=&AT(arq[l->id],r);dat_t*d=&AT(rq[q->ch],w);int n=q->beats-l->i;if(n>K)n=K;
    memcpy(d->d,&ram[l->id][(q->addr+l->i*SB)&65535],n*SB);d->n=n;l->i+=n;}
   DELAY(K);
   PUT(rq[AT(arq[l->id],r).ch]);}
  POP(arq[l->id]);}
END
TASK(wr_ram,int x;)
 for(;;){AW_HAS(wq[l->id]);
  DELAY(K);
  {dat_t*d=&AT(wq[l->id],r);uint8_t*p=&ram[l->id][d->addr&65535];
   for(int i=0;i<d->n;i++,p+=SB){if(d->keep[i]==(uint8_t)((1u<<SB)-1))memcpy(p,&d->d[i],SB);else for(int b=0;b<SB;b++)if(d->keep[i]>>b&1)p[b]=((uint8_t*)&d->d[i])[b];}
   if(d->blast){iq_t*b=&bq[d->ch];int la=d->last;AT(*b,w)=la;PUT(*b);}}
  POP(wq[l->id]);}
END
/* address side + descriptor source */
TASK(rd_addr,uint32_t addr;int left;int e;)
 for(;;){l->addr=(l->id%M)*65536+l->id*2*SLOT;l->left=LEN;
  while(l->left){AW_ROOM(arq[l->addr>>16]);
   {int off=l->addr&(SB-1),b=16*SB-off,to4k=4096-(l->addr&4095);if(l->left<b)b=l->left;if(to4k<b)b=to4k;
    req_t*q=&AT(arq[l->addr>>16],w);q->addr=l->addr;q->beats=(b+off-1)/SB+1;q->ch=l->id;PUT(arq[l->addr>>16]);l->addr+=b;l->left-=b;}}
  do{AW_HAS(bq[l->id]);l->e=AT(bq[l->id],r);POP(bq[l->id]);}while(!l->e);
  done+=LEN;
  if(GAP){DELAY(GAP);}}
END
TASK(rd_data,W save;int left;int sh;)
 for(;;){l->left=LEN/SB;l->sh=SB;
  while(l->left){AW_HAS(rq[l->id]);
   AW_ROOM(ax[l->id]);
   {dat_t*s=&AT(rq[l->id],r),*d=&AT(ax[l->id],w);int n=s->n;W sv=l->save;int sh=l->sh;
    for(int i=0;i<n;i++){W x=s->d[i];d->d[i]=sh==SB?x:(W)((sv>>(8*sh))|(x<<(8*(SB-sh))));d->keep[i]=(1u<<SB)-1;sv=x;}
    l->save=sv;l->left-=n;d->n=n;d->last=l->left==0;}
   POP(rq[l->id]);PUT(ax[l->id]);}}
END
TASK(wr_eng,uint32_t addr;int left;int bl;W save;int ks;int sh;)
 for(;;){l->addr=((l->id+1)%M)*65536+l->id*2*SLOT+SLOT;l->left=LEN/SB;l->bl=16;l->sh=SB;
  while(l->left){AW_HAS(ax[l->id]);
   AW_ROOM(wq[l->addr>>16]);
   {dat_t*s=&AT(ax[l->id],r),*d=&AT(wq[l->addr>>16],w);int n=s->n;W sv=l->save;int sh=l->sh,ks=l->ks;
    for(int i=0;i<n;i++){W x=s->d[i];int k=s->keep[i];d->d[i]=sh==SB?x:(W)((sv>>(8*sh))|(x<<(8*(SB-sh))));
      d->keep[i]=((k<<SB|ks)>>(sh==SB?SB:sh))&((1u<<SB)-1);sv=x;ks=k;}
    l->save=sv;l->ks=ks;l->left-=n;l->bl-=n;d->n=n;d->ch=l->id;d->addr=l->addr;d->blast=l->bl==0;d->last=l->left==0;if(!l->bl)l->bl=16;}
   PUT(wq[l->addr>>16]);l->addr+=AT(ax[l->id],r).n*SB;POP(ax[l->id]);}}
END
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
int main(int c,char**v){(void)c;uint64_t cyc=atol(v[1]);zsp_alloc_t a;zsp_timebase_t tb;zsp_alloc_malloc_init(&a);zsp_timebase_init(&tb,&a,ZSP_TIME_NS);
 for(int m=0;m<M;m++)for(int i=0;i<65536;i++)ram[m][i]=rand();
 for(int m=0;m<M;m++){zsp_timebase_thread_create(&tb,rd_ram,0,m);zsp_timebase_thread_create(&tb,wr_ram,0,m);}
 for(int i=0;i<N;i++){zsp_timebase_thread_create(&tb,rd_addr,0,i);zsp_timebase_thread_create(&tb,rd_data,0,i);zsp_timebase_thread_create(&tb,wr_eng,0,i);}
 for(int r=1;r<=3;r++){uint64_t b=done,s=resumes;double t=now();zsp_timebase_run_until(&tb,ZSP_TIME_NS(cyc*r));t=now()-t;b=done-b;s=resumes-s;
  printf("%8.1f Mcyc/s %8.1f MB/s %6.2f B/cyc %7.2f resumes/16beats\n",cyc/t/1e6,b/t/1e6,(double)b/cyc,s*16.0*SB/b);}
 int bad=0;for(int i=0;i<N;i++)bad+=!!memcmp(&ram[i%M][i*2*SLOT],&ram[(i+1)%M][i*2*SLOT+SLOT],LEN);printf("copy errors: %d\n",bad);return bad;}
