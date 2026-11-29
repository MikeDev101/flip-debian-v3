#ifndef FLIP_DURABLE_STORE_OUTCOME_H
#define FLIP_DURABLE_STORE_OUTCOME_H
#include "job_completion.h"
/* Only the durable message/call-store CLIs use this contract. Exit3 from an
 * unrelated helper can mean something else and must not pass through here. */
enum store_outcome { STORE_CONFIRMED, STORE_FAILED, STORE_UNCONFIRMED };
static inline enum store_outcome store_outcome_of(int status)
{
    if(status==0)return STORE_CONFIRMED;
    if(status==1 || status==2)return STORE_FAILED;
    return status==3 || !job_completion_not_dispatched()?STORE_UNCONFIRMED:STORE_FAILED;
}
static inline const char *store_outcome_text(int status,const char *confirmed,const char *failed)
{
    enum store_outcome result=store_outcome_of(status);
    return result==STORE_UNCONFIRMED?"Unconfirmed":result==STORE_CONFIRMED?confirmed:failed;
}
#endif
