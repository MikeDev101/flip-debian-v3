/* Shipping RfxSimStatusData: ARM32 296-byte card status, app stride32.
 * Copy only the selected application's AID during the callback. Never retain
 * vendor-owned pointers, labels or subscriber identifiers. */
enum { SIM_AID_CAP=64 };
struct sim_application_status {
    int type,state,perso;
    const char *aid,*label;
    int pin1_replaced,pin1,pin2;
};
struct sim_card_status {
    int card,pin,gsm,cdma,ims,count;
    struct sim_application_status apps[8];
    int physical_slot;
    const char *atr,*iccid,*eid;
};
#ifndef FLIP_RILD_HOST_TEST
_Static_assert(sizeof(struct sim_card_status)==296,"stock SIM status ABI");
_Static_assert(sizeof(struct sim_application_status)==32,"stock SIM app stride");
_Static_assert(offsetof(struct sim_card_status,apps)==24,"stock SIM apps offset");
_Static_assert(offsetof(struct sim_card_status,gsm)==8,"stock SIM subscription offset");
_Static_assert(offsetof(struct sim_application_status,aid)==12,"stock SIM AID offset");
#endif
static int sim_application_aid(const void *data,size_t size,char aid[SIM_AID_CAP],int *type,int *state)
{
    aid[0]=0;
    if(!data || size!=sizeof(struct sim_card_status))return -1;
    struct sim_card_status card;memcpy(&card,data,sizeof card);
    if(card.card!=1 || card.count<1 || card.count>8)return -1;
    /* Prefer the active3GPP application; a card with only3GPP2 uses its
     * subscription index instead. Do not select IMS or the first app by guess. */
    int index=card.gsm==-1 ? card.cdma:card.gsm;
    if(index<0 || index>=card.count)return -1;
    const struct sim_application_status *app=&card.apps[index];
    if(app->type<1 || app->type>5)return -1;
    const char *value=app->aid ? app->aid:"";
    size_t n=strnlen(value,SIM_AID_CAP);
    if(n==SIM_AID_CAP)return -1;
    /* Framework convertNullToEmptyString preserves an absent AID as "".
     * Some locked applications have no AID yet; never invent one or prevent
     * PIN entry merely because it is empty. The native handler decides support. */
    for(size_t i=0;i<n;i++)
        if(!((value[i]>='0' && value[i]<='9') || (value[i]>='A' && value[i]<='Z') ||
             (value[i]>='a' && value[i]<='z')))return -1;
    memcpy(aid,value,n+1);
    *type=app->type;*state=app->state;
    return 0;
}
