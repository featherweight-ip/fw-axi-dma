#include "Vtop.h"
#include "verilated.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
int main(int c,char**v){long n=atol(v[1]);Vtop*t=new Vtop;t->rst=1;t->clk=0;
 for(int i=0;i<20;i++){t->clk^=1;t->eval();} t->rst=0;
 for(int k=0;k<3;k++){unsigned long b0=t->bytes_done;auto a=std::chrono::steady_clock::now();
 for(long i=0;i<n;i++){t->clk=1;t->eval();t->clk=0;t->eval();}
 double s=std::chrono::duration<double>(std::chrono::steady_clock::now()-a).count();double b=t->bytes_done-b0;
 printf("%.3f Mcyc/s  %.1f MB/s  %.2f bytes/cycle\n",n/s/1e6,b/s/1e6,b/n);}}
