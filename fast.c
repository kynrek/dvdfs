/* The slow parts of dvdfs.py (patch) and stamps.py (nav, _fill) in C; same results byte for byte (tests/test_dvdfs.py).
   gcc -O2 -shared -fPIC -o libdvdfast.so fast.c -lm        fill() returns 1 for anything unusual: the Python version then decides. */
#include <stdint.h>
#include <string.h>
#include <math.h>
#define SEC 2048
#define OUT 2176
#define M33 0x1ffffffffLL
#define MAXP 8192
#define MAXF 4096
typedef uint8_t u8; typedef int64_t i64;
static inline int sc(const u8*b){return b[0]==0&&b[1]==0&&b[2]==1;}
static i64 ts(const u8*b){return (i64)(b[0]>>1&7)<<30|(i64)b[1]<<22|(i64)(b[2]>>1)<<15|(i64)b[3]<<7|b[4]>>1;}
static void put(u8*b,int tag,i64 t){b[0]=tag<<4|(t>>30&7)<<1|1;b[1]=t>>22;b[2]=(t>>15&127)<<1|1;b[3]=t>>7;b[4]=(t&127)<<1|1;}
static void add_ts(u8*b,i64 add){i64 v=(ts(b)+add)&M33;b[0]=(b[0]&0xf0)|((v>>29)&0xe)|1;b[1]=v>>22;b[2]=(v>>14&254)|1;b[3]=v>>7;b[4]=(v<<1&254)|1;}
void patch(u8*buf,i64 len,i64 start,i64 add){
  for(i64 p=start;p+SEC<=len;p+=SEC){
    u8*b=buf+p; if(!(sc(b)&&b[3]==0xba)||(b[4]&0xc0)!=0x40) continue;
    uint64_t x=0; for(int i=4;i<10;i++) x=x<<8|b[i];
    i64 s=(i64)(x>>43&7)<<30|(i64)(x>>27&0x7fff)<<15|(i64)(x>>11&0x7fff); s=(s+add)&M33;
    x=(x&~(7ULL<<43|0x7fffULL<<27|0x7fffULL<<11))|(uint64_t)(s>>30)<<43|(uint64_t)(s>>15&0x7fff)<<27|(uint64_t)(s&0x7fff)<<11;
    for(int i=9;i>=4;i--){b[i]=x;x>>=8;}
    i64 o=p+14+(b[13]&7),end=p+SEC;
    while(o+9<=end&&sc(buf+o)){
      int sid=buf[o+3],ln=buf[o+4]<<8|buf[o+5];
      if(sid==0xbf&&buf[o+6]==0&&o-p==0x26){
        static const int q[3]={0x39,0x3d,0x41};
        for(int i=0;i<3;i++){u8*c=b+q[i];uint32_t v=(uint32_t)c[0]<<24|c[1]<<16|c[2]<<8|c[3];if(v){v=(uint32_t)(v+add);c[0]=v>>24;c[1]=v>>16;c[2]=v>>8;c[3]=v;}}
      }else if((sid==0xbd||(sid>=0xc0&&sid<=0xef))&&(buf[o+6]&0xc0)==0x80){
        int f=buf[o+7]>>6; if(f&2&&o+14<=len) add_ts(buf+o+9,add); if(f==3&&o+19<=len) add_ts(buf+o+14,add);
      }
      o+=6+ln;
    }
  }
}
/* first nav pack at or after sector s of buf (n sectors); -1 when there is none */
i64 nav(const u8*b,i64 s,i64 n){for(;s<n;s++){const u8*p=b+s*SEC;if(sc(p+14)&&p[17]==0xbb&&sc(p+0x26)&&p[0x29]==0xbf)return s;}return -1;}
/* last nav pack at or before sector s */
i64 navback(const u8*b,i64 s){for(;s>=0;s--){const u8*p=b+s*SEC;if(sc(p+14)&&p[17]==0xbb&&sc(p+0x26)&&p[0x29]==0xbf)return s;}return -1;}

typedef struct{i64 p,o,a,e,at,pts,dts;}Pk;
typedef struct{i64 u;int type,tr,f,sec,gop;i64 own,odts,T,D;int hown,hodts,hT,hD,show;}Pic;
static double rate(int c){static const double r[9]={0,1876.875,1875,1800,1501.5,1500,900,750.75,750};return c>=1&&c<=8?r[c]:0;}
static int pad(u8*q,i64 n){ if(n<=0)return 0; q[0]=q[1]=0;q[2]=1;q[3]=0xbe;q[4]=(n-6)>>8;q[5]=n-6;memset(q+6,0xff,n-6);return 0;}
int fill(const u8*buf,i64 len,u8*out,u8*es,void*work,i64 worksize){
  Pk*P=work; Pic*c=(Pic*)(P+MAXP); int*ord=(int*)(c+MAXF); i64*ak=(i64*)(ord+MAXF),*at0=ak+2*MAXF; int*g0=(int*)(at0+2*MAXF),*g1=g0+MAXF,*a0=g1+MAXF,*a1=a0+MAXF,*tot=a1+MAXF;
  if((u8*)(tot+MAXF)>(u8*)work+worksize) return 2;
  int nP=0,n=0; i64 E=0;
  for(i64 p=0;p<len;p+=SEC){
    if(!(sc(buf+p)&&buf[p+3]==0xba)) continue;
    i64 o=p+14+(buf[p+13]&7);
    while(o+9<=p+SEC&&sc(buf+o)){
      i64 e=o+6+(buf[o+4]<<8|buf[o+5]); if(e>p+SEC) return 1;
      if(buf[o+3]==0xe0){
        if((buf[o+6]&0xc0)!=0x80||nP>=MAXP) return 1;
        int f=buf[o+7]>>6; i64 a=o+9+buf[o+8]; if(a>e) return 1;
        P[nP++]=(Pk){p,o,a,e,E,f&2?ts(buf+o+9):-1,f==3?ts(buf+o+14):-1}; memcpy(es+E,buf+a,e-a); E+=e-a;
      }
      o=e;
    }
  }
  if(!nP) return 1;
  double field=0; i64 unit=-1; int gop=0;
  for(i64 o=0;;){
    const u8*q=es+o; i64 lim=E-2; int hit=0;
    while(o<lim){ q=memchr(es+o+2,1,E-o-2); if(!q){o=lim;break;} o=q-es-2; if(es[o]==0&&es[o+1]==0){hit=1;break;} o++; }
    if(!hit||o+6>E) break;
    int k=es[o+3];
    if(k==0xb3&&unit<0){unit=o;field=o+8<=E?rate(es[o+7]&15):0;}
    else if(k==0xb8){gop++;if(unit<0)unit=o;}
    else if(k==0){ if(n>=MAXF) return 1; Pic*x=c+n++; memset(x,0,sizeof*x); x->u=unit<0?o:unit;x->type=es[o+5]>>3&7;x->tr=es[o+4]<<2|es[o+5]>>6;x->f=2;x->gop=gop;unit=-1; }
    else if(k==0xb5&&n&&es[o+4]>>4==8&&o+9<=E){
      int s=es[o+6]&3; Pic*x=c+n-1;
      if(s!=3){x->f=1;Pic*q=n>1?x-1:0;x->sec=q&&q->f==1&&!q->sec&&q->tr==x->tr&&q->gop==x->gop;}
      else if(es[o+7]&2) x->f=3;
    }
    o+=3;
  }
  if(!n) return 1;
  for(int i=0,k=0;i<nP;i++){
    i64 end=P[i].at+P[i].e-P[i].a;
    while(k<n&&c[k].u<P[i].at) k++;
    if(P[i].pts<0) continue;
    int w=k; if(P[i].dts>=0) while(w<n&&c[w].u<end&&(c[w].type==3||c[w].sec)) w++;
    if(w<n&&c[w].u<end){c[w].hown=1;c[w].own=P[i].pts;c[w].hodts=P[i].dts>=0;c[w].odts=P[i].dts;}
  }
  if(field==0) field=1501.5;
  int nG=0,nA=0;
  for(int i=0;i<n;){
    int j=i; while(j<n&&c[j].gop==c[i].gop) j++;
    int m=0,*F=ord; for(int k=i;k<j;k++) if(!c[k].sec){int z=m++;while(z>0&&c[F[z-1]].tr>c[k].tr){F[z]=F[z-1];z--;}F[z]=k;}
    int s=0; a0[nG]=nA;
    for(int z=0;z<m;z++){ if(z&&c[F[z]].tr==c[F[z-1]].tr) return 1; Pic*x=c+F[z]; x->show=s; s+=x->f!=1?x->f:2; if(x->hown){ak[nA]=x->show;at0[nA++]=x->own;} }
    for(int k=i;k<j;k++) if(c[k].sec&&c[k].hown&&k>i&&!c[k-1].sec){ak[nA]=c[k-1].show+1;at0[nA++]=c[k].own;}
    a1[nG]=nA;g0[nG]=i;g1[nG]=j;tot[nG++]=s; i=j;
  }
  for(int q=0;q<nG;q++){
    if(a1[q]>a0[q]) continue;
    i64 s=0,k=0,t=0; int ok=0;
    for(int w=q-1;w>=0;w--){s+=tot[w];if(a1[w]>a0[w]){k=ak[a0[w]]-s;t=at0[a0[w]];ok=1;break;}}
    if(!ok){s=tot[q];for(int w=q+1;w<nG;w++){if(a1[w]>a0[w]){k=s+ak[a0[w]];t=at0[a0[w]];ok=1;break;}s+=tot[w];}}
    if(ok){if(nA>=2*MAXF)return 1;ak[nA]=k;at0[nA]=t;a0[q]=nA++;a1[q]=nA;}
  }
  for(int q=0;q<nG;q++){
    for(int i=g0[q];i<g1[q];i++){ Pic*x=c+i; if(x->sec) continue;
      if(x->hown){x->T=x->own;x->hT=1;}
      else if(a1[q]>a0[q]){ i64 best=-1;int b=0; for(int z=a0[q];z<a1[q];z++){i64 d=ak[z]-x->show;if(d<0)d=-d;if(best<0||d<best){best=d;b=z;}} x->T=(i64)rint(at0[b]+(double)(x->show-ak[b])*field)&M33;x->hT=1; }
    }
    for(int i=g0[q];i<g1[q];i++) if(c[i].sec&&i&&c[i-1].hT){c[i].T=c[i].hown?c[i].own:((i64)rint(c[i-1].T+field)&M33);c[i].hT=1;}
  }
  int last=-1;
  for(int i=0;i<n;i++){ Pic*x=c+i;
    if(x->hown&&x->hodts){x->D=x->odts;x->hD=1;}
    else if(x->type!=3&&!x->sec&&last>=0&&c[last].hT){x->D=c[last].T;x->hD=1;}
    else if(x->sec&&i&&c[i-1].hD){x->D=(i64)rint(c[i-1].D+field)&M33;x->hD=1;}
    if(x->type!=3&&!x->sec) last=i;
  }
  int i=0,k=0; u8*q=out;
  for(i64 p=0;p<len;p+=SEC,q+=OUT){
    if(i>=nP||P[i].p!=p){memcpy(q,buf+p,SEC);pad(q+SEC,OUT-SEC);continue;}
    i64 pos=p,w=0; const i64 cap=OUT;
#define W(src,l) do{i64 l_=(l);if(l_<0||w+l_>cap)return 1;memcpy(q+w,(src),l_);w+=l_;}while(0)
    for(;i<nP&&P[i].p==p;i++){ Pk*x=P+i; i64 lo=x->at,hi=lo+x->e-x->a; i64 cs[256]; int ci[256],m=0;
      if(k&&c[k-1].u<lo&&lo<c[k-1].u+4&&c[k-1].hT){cs[m]=lo;ci[m++]=k-1;}
      while(k<n&&c[k].u<hi){if(m>=250)return 1;cs[m]=c[k].u;ci[m++]=k++;}
      W(buf+pos,x->o-pos); pos=x->e;
      if(!m||(m==1&&c[ci[0]].hown)){W(buf+x->o,x->e-x->o);continue;}
      int fb=buf[x->o+7],first=1;
      for(int z=cs[0]>lo?-1:0;z<m;z++){
        i64 st=z<0?lo:cs[z],en=z+1<m?cs[z+1]:hi; u8 h[300]; int hl=0,fl=0;
        if(z>=0&&c[ci[z]].hT){Pic*y=c+ci[z]; if(y->hD&&y->D!=y->T){put(h,3,y->T);put(h+5,1,y->D);hl=10;fl=0xc0;}else{put(h,2,y->T);hl=5;fl=0x80;}}
        if(first){ if(fb&0x3f){static const int sk[4]={0,0,5,10};i64 f=x->o+9+sk[fb>>6],l=x->a-f;if(l>0){memcpy(h+hl,buf+f,l);hl+=l;}} fl|=fb&0x3f;first=0; }
        if(hl>255) return 1;
        i64 pl=3+hl+en-st; u8 H[9]={0,0,1,0xe0,pl>>8,pl,buf[x->o+6],fl,hl}; W(H,9);W(h,hl);W(es+st,en-st);
      }
    }
    W(buf+pos,p+SEC-pos); i64 left=OUT-w; if(left!=0&&left<6) return 1; pad(q+w,left);
  }
  return 0;
}
