/* Sizing sketch, hand written: TRANSFER level. N channels, M RAMs. One job = claim source pages shared and destination pages
   exclusive, wait for a time from a simple shared-bandwidth model, copy once, release. On rt-core. */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "zsp_timebase.h"
#ifndef LEN
#define LEN 4096
#endif
#define N 8
#define M 4
#define SB 4
#define PG 4096
#define SLOT ((LEN+PG-1)/PG*PG)
#define RAMSZ (2*N*SLOT)
static uint8_t *ram[M]; static int16_t *own[M];   /* page: >0 readers, -1 writer */
static uint64_t rfree[M],wfree[M],done,conf,resumes;
static int claim(int m,uint32_t a,int n,int ex){for(uint32_t p=a/PG;p<=(a+n-1)/PG;p++){if(ex?own[m][p]!=0:own[m][p]<0)return 0;}
 for(uint32_t p=a/PG;p<=(a+n-1)/PG;p++)own[m][p]+=ex?-1:1;return 1;}
static void rel(int m,uint32_t a,int n,int ex){for(uint32_t p=a/PG;p<=(a+n-1)/PG;p++)own[m][p]-=ex?-1:1;}
static zsp_frame_t*job(zsp_timebase_t*tb,zsp_thread_t*thread,int idx,va_list*args){
 typedef struct{int id;}L;zsp_frame_t*ret=thread->leaf;resumes++;
 if(!idx){ret=zsp_timebase_alloc_frame(thread,sizeof(L),job);zsp_frame_locals(ret,L)->id=va_arg(*args,int);ret->idx=1;return ret;}
 L*l=zsp_frame_locals(ret,L);int s=l->id%M,d=(l->id+1)%M;uint32_t sa=l->id*2*SLOT,da=sa+SLOT;
 if(idx==2)goto R;
 for(;;){
  if(!claim(s,sa,LEN,0)||!claim(d,da,LEN,1)){conf++;return ret;}
  {uint64_t now=tb->current_time,beats=(LEN+SB-1)/SB,a=rfree[s]>now?rfree[s]:now,b=wfree[d]>a?wfree[d]:a;rfree[s]=a+beats;wfree[d]=b+beats;
   ret->idx=2;if(zsp_timebase_wait(thread,ZSP_TIME_NS(b+beats+8-now)))return ret;}
  R: memcpy(ram[d]+da,ram[s]+sa,LEN);ram[s][sa+(done&(LEN-1))]^=1;rel(s,sa,LEN,0);rel(d,da,LEN,1);done+=LEN;
 }}
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
int main(void){zsp_alloc_t a;zsp_timebase_t tb;zsp_alloc_malloc_init(&a);zsp_timebase_init(&tb,&a,ZSP_TIME_NS);
 for(int m=0;m<M;m++){ram[m]=aligned_alloc(4096,RAMSZ);for(int i=0;i<RAMSZ;i++)ram[m][i]=rand();own[m]=calloc(RAMSZ/PG,2);}
 for(int i=0;i<N;i++)zsp_timebase_thread_create(&tb,job,0,i);
 uint64_t cyc=(uint64_t)LEN*500000/16; if(cyc>4000000000ull)cyc=4000000000ull;
 for(int r=1;r<=3;r++){uint64_t b=done;double t=now();zsp_timebase_run_until(&tb,ZSP_TIME_NS(cyc*r));t=now()-t;b=done-b;
 if(r>1)printf("LEN=%-7d %9.0f Mcyc/s %9.0f MB/s %6.2f B/cyc %6.0f ns/job conflicts=%lu\n",LEN,cyc/t/1e6,b/t/1e6,(double)b/cyc,t*1e9/((double)b/LEN),conf);}}
