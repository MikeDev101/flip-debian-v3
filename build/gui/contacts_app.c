/* Contacts and dry-run vCard import. Local work is native; large imports run as
 * a short-lived native helper so keypad input and calls remain responsive. */
#define _GNU_SOURCE
#include "flipui.h"
#include "contacts.h"
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define CONTACT_ROWS 40
static fc_book *book;
static bool importing;
static const char *store(void)
{
    const char *path=getenv("FLIP_CONTACTS");return path ? path : "/var/lib/flip/contacts";
}
static unsigned revision;
unsigned contacts_revision(void) {return revision;}
/* What a number is, in the words of stock's contact card; the editor's fields and the contact page use them. */
static const char *number_kind(char type)
{
    return type==FC_HOME ? "Home" : type==FC_WORK ? "Work" : type==FC_OTHER ? "Other" : "Mobile";
}
static bool reload(void)
{
    fc_book *fresh=fc_open(store());
    if (!fresh) {shell_toast("Contacts unavailable");return false;}
    fc_close(book);book=fresh;revision++;return true;
}
unsigned contacts_dial_matches(const char *digits, struct dial_match *out, unsigned max)
{
    if (!book) book=fc_open(store());
    fc_match found[16];
    int count=book ? fc_search_digits(book,digits,found,16) : 0;
    unsigned n=0;
    for (int i=0;i<count && n<max;i++) {
        const fc_contact *c=fc_get(book,found[i].id);
        if (!c || found[i].number_index>=c->n_numbers || !c->numbers[found[i].number_index].number[0]) continue;   /* nothing to dial */
        snprintf(out[n].name,sizeof out[n].name,"%s",c->name);
        snprintf(out[n].number,sizeof out[n].number,"%s",c->numbers[found[i].number_index].number);
        n++;
    }
    return n;
}
const char *contacts_name(const char *number)
{
    if (!book) book=fc_open(store());
    const fc_contact *c=fc_lookup_number(book,number,NULL);return c && c->name[0] ? c->name : number;
}
/* A contact's photo (stock Gallery "Set as contact photo"): FLIP_CONTACT_PHOTOS/<id>.bgra, PHOTO_SIDE square, written
 * by flip-media. Ids are never reused, so a file is that contact's until the contact is deleted. */
#define PHOTO_SIDE 96
static void photo_path(uint32_t id,char *out,size_t size)
{
    const char *dir=getenv("FLIP_CONTACT_PHOTOS");
    snprintf(out,size,"%s/%u.bgra",dir && dir[0] ? dir : "/var/lib/flip/contact-photos",id);
}
#define LIST_PHOTO 32
lv_obj_t *contacts_photo(lv_obj_t *parent,const char *number)
{
    if (!book) book=fc_open(store());
    const fc_contact *c=number && number[0] ? fc_lookup_number(book,number,NULL) : NULL;
    char path[PATH_MAX];if (!c) return NULL;
    photo_path(c->id,path,sizeof path);return page_photo(parent,path,PHOTO_SIDE,false);
}
/* stock "Route to voicemail": this caller's calls are ended unanswered by the ring hook; the call screen stays down */
bool contacts_routes_to_voicemail(const char *number)
{
    if (!book) book=fc_open(store());
    const fc_contact *c=number && number[0] ? fc_lookup_number(book,number,NULL) : NULL;return c && c->voicemail;
}
static bool save(void)
{
    if (!fc_save(book)) {revision++;return true;}
    shell_toast("Could not save contacts");reload();return false;
}
static void back(page_t *p) {(void)p;page_pop();}
static void contact_page_destroy(page_t *p) {free(p->ctx);}
static void detail(uint32_t id);
/* The list, or a picker of one contact (speed dial, a photo): picked gets the chosen id and arg. */
typedef void (*contact_picked)(uint32_t id,intptr_t arg);
static void speed_pick_contact(uint32_t id,intptr_t slot);
static void open_list(const char *title,contact_picked picked,intptr_t arg);
static void speed_list(int slot) {open_list("Assign speed dial",speed_pick_contact,slot);}
struct contact_list {
    lv_obj_t *list;
    unsigned offset;
    uint32_t selected;
    contact_picked picked;
    intptr_t arg;
    bool start_new;
};
/* One field per stored number (Mobile/Home/Work/Other), plus one empty field to add a number while below FC_NUMBERS.
 * Clearing a field removes that number; non-empty fields are validated and mapped through fc_save_edit. */
struct edit_contact {fc_contact value;lv_obj_t *name,*numbers[FC_NUMBERS],*email;unsigned fields;};
static void editor(page_t *parent, uint32_t id);
static void refresh_list(page_t *p,bool keep);
static void focused(lv_event_t *e)   /* also on Previous and More, which are no contact (0) */
{
    struct contact_list *c=page_top()->ctx;c->selected=(uint32_t)(uintptr_t)lv_event_get_user_data(e);
}
static void contact_clicked(lv_event_t *e)
{
    struct contact_list *c=page_top()->ctx;
    uint32_t id=(uint32_t)(uintptr_t)lv_event_get_user_data(e);
    if (c->picked) c->picked(id,c->arg);
    else detail(id);
}
static void more(lv_event_t *e)
{
    page_t *p=page_top();struct contact_list *c=p->ctx;c->offset+=CONTACT_ROWS;refresh_list(p,false);
}
static void previous(lv_event_t *e)
{
    page_t *p=page_top();struct contact_list *c=p->ctx;c->offset=c->offset>=CONTACT_ROWS ? c->offset-CONTACT_ROWS:0;refresh_list(p,false);
}
static const fc_contact *listed(page_t *p,const fc_match *matches,int i)   /* the i-th contact of the list shown */
{
    return p->search[0] ? fc_get(book,matches[i].id) : fc_at(book,i);
}
/* keep: the same list shown again (after a detail, an edit, a call): the focused contact stays focused, on
 * whichever page of rows now holds it, at the same height; if it is gone (deleted, or renamed out of the search),
 * the contact now at its position in the list takes its place. */
static void refresh_list(page_t *p,bool keep)
{
    struct contact_list *c=p->ctx;
    struct page_place place=keep ? page_place_note(p):(struct page_place){-1,0};uint32_t kept=place.index>=0 ? c->selected:0;
    int position=kept ? (int)c->offset+place.index-(c->offset ? 1:0):-1;
    lv_obj_clean(c->list);c->selected=0;
    int count=fc_count(book),shown=0;fc_match *matches=calloc((size_t)count+1,sizeof *matches);if(!matches){page_empty(c->list,"Contacts unavailable");return;}
    if (p->search[0]) {count=fc_search_digits(book,p->search,matches,(unsigned)count);}
    for (int i=0;kept && i<count;i++) {const fc_contact *contact=listed(p,matches,i);if (contact && contact->id==kept) {position=i;break;}}
    if (position>=count) position=count-1;
    if (position>=0) {const fc_contact *contact=listed(p,matches,position);kept=contact ? contact->id:0;c->offset=(unsigned)position/CONTACT_ROWS*CONTACT_ROWS;}
    if (c->offset>=(unsigned)count) c->offset=0;
    lv_obj_t *same=NULL,*row;
    bool any_photo=false;                              /* a photo in the rows shown: the names keep one column */
    for (unsigned i=c->offset;i<(unsigned)count && i<c->offset+CONTACT_ROWS && !any_photo;i++) {
        const fc_contact *contact=listed(p,matches,(int)i);char photo[PATH_MAX];
        if (contact) {photo_path(contact->id,photo,sizeof photo);any_photo=!access(photo,F_OK);}
    }
    if (c->offset) {row=list_item(p,c->list,LV_SYMBOL_UP,"Previous",previous,NULL);lv_obj_add_event_cb(row,focused,LV_EVENT_FOCUSED,NULL);}
    for (unsigned i=c->offset;i<(unsigned)count && shown<CONTACT_ROWS;i++,shown++) {
        const fc_contact *contact=listed(p,matches,(int)i);
        if (!contact) continue;
        row=list_item(p,c->list,NULL,contact->name,contact_clicked,(void *)(uintptr_t)contact->id);
        char photo[PATH_MAX];photo_path(contact->id,photo,sizeof photo);
        page_row_photo(row,photo,PHOTO_SIDE,LIST_PHOTO,any_photo);        /* stock ContactListItemView's photo */
        lv_obj_add_event_cb(row,focused,LV_EVENT_FOCUSED,(void *)(uintptr_t)contact->id);
        if (!c->selected && !c->offset) c->selected=contact->id;
        if (contact->id==kept) same=row;
    }
    if (c->offset+(unsigned)shown<(unsigned)count) {row=list_item(p,c->list,LV_SYMBOL_DOWN,"More",more,NULL);lv_obj_add_event_cb(row,focused,LV_EVENT_FOCUSED,NULL);}
    free(matches);
    if (!shown && !p->search[0]) page_empty(c->list,"No contacts");
    /* no contacts at all: OK starts a new one (a failed search keeps the centre key empty) */
    c->start_new=!shown && !p->search[0];
    page_set_softkeys(p,c->picked ? "":"Options",shown ? (c->picked ? "Select":"Open"):c->start_new ? "New":"", "Back");
    page_search_refresh(p);
    if (keep) page_place_restore(p,place,same);
}
static void shown(page_t *p) {if (reload()) refresh_list(p,true);}
static void new_contact(page_t *p);
static bool list_key(page_t *p,int code)
{
    struct contact_list *c=p->ctx;
    if (code==K_OK && c->start_new) {new_contact(p);return true;}
    if (code==K_CALL && c->picked) return true;
    if (code==K_CALL && c->selected) {
        const fc_contact *contact=fc_get(book,c->selected);
        if (contact && contact->n_numbers) apps_dial_number(contact->numbers[0].number);
        return true;
    }
    return false;
}
static void new_contact(page_t *p) {editor(p,0);}
static void export_clicked(lv_event_t *e)
{
    if (importing) {shell_toast("Importing");return;}
    /* Export to phone storage is explicit and never replaces an existing file. */
    mkdir("/var/lib/flip/media",0700);
    char path[160];time_t now=time(NULL);struct tm tm;localtime_r(&now,&tm);
    char date[64];strftime(date,sizeof date,"%Y%m%d-%H%M%S",&tm);
    snprintf(path,sizeof path,"/var/lib/flip/media/Contacts-%s.vcf",date);
    const char *argv[]={"flip-contacts","export",path,NULL};
    /* Completion is handled below; no resident export process. */
    extern void contacts_exported(int,const char *,void *);
    job_run_argv(argv,contacts_exported,NULL,true);
}
void contacts_exported(int status,const char *out,void *user)
{
    (void)out;(void)user;shell_toast_outcome(status ? "Export failed":"Contacts exported");
}
static void option_new(void *user) {(void)user;new_contact(page_top());}
static void option_import(void *user) {(void)user;files_pick_contacts();}
static void option_export(void *user) {(void)user;export_clicked(NULL);}
static void contacts_search(page_t *p) {struct contact_list *c=p->ctx;c->offset=0;refresh_list(p,false);}
PAGE_OPTIONS_KEY(options, {LV_SYMBOL_PLUS,"New",option_new}, {LV_SYMBOL_DOWNLOAD,"Import",option_import},
                 {LV_SYMBOL_UPLOAD,"Export",option_export})
static void open_list(const char *title,contact_picked picked,intptr_t arg)
{
    struct contact_list *c=calloc(1,sizeof *c);if (!c) return;
    page_t *p=page_push(title);if (!p) {free(c);return;}
    c->picked=picked;c->arg=arg;
    p->ctx=c;p->on_destroy=contact_page_destroy;p->on_show=shown;p->on_key=list_key;
    p->on_left=picked ? NULL:options;
    p->searchable=true;p->on_search=contacts_search;c->list=page_list(p);refresh_list(p,false);
}
void contacts_open(void)
{
    /* A second Contacts press keeps the selection or the edit in progress. */
    page_t *current=page_top();
    if (current && current->on_destroy==contact_page_destroy) return;
    if (reload()) open_list("Contacts",NULL,0);
}
static const fc_contact *speed_contact(int slot,int *index)
{
    uint32_t id=fc_speed_get(book,slot,index);
    const fc_contact *c=fc_get(book,id);
    return c && *index>=0 && *index<c->n_numbers ? c:NULL;
}
bool contacts_speed_hold(int slot,char *number,size_t size)
{
    if (!reload()) return false;
    int index=0;
    const fc_contact *c=speed_contact(slot,&index);
    if (!c) {speed_list(slot);return false;}
    int length=snprintf(number,size,"%s",c->numbers[index].number);
    if (length<0 || (size_t)length>=size) {shell_toast("Invalid number");return false;}
    return true;
}
static bool speed_assign(int slot,uint32_t id,int index)
{
    if (importing) {shell_toast("Importing");return false;}
    if (fc_speed_set(book,slot,id,index)) {shell_toast("Number unavailable");return false;}
    return save();
}
struct speed_choice {fc_contact contact;int slot;};
static bool speed_choice_key(page_t *p,int code) {(void)p;return code==K_CALL;}
static void speed_number_selected(lv_event_t *event)
{
    struct speed_choice *choice=page_top()->ctx;
    int index=(int)(intptr_t)lv_event_get_user_data(event);
    const fc_contact *c=fc_get(book,choice->contact.id);
    if (!c || index>=c->n_numbers || strcmp(c->numbers[index].number,choice->contact.numbers[index].number)) {
        shell_toast("Number unavailable");return;
    }
    if (speed_assign(choice->slot,c->id,index)) {page_pop();page_pop();}
}
static void speed_pick_contact(uint32_t id,intptr_t pick_slot)
{
    int slot=(int)pick_slot;
    const fc_contact *c=fc_get(book,id);
    if (!c || !c->n_numbers) {shell_toast("No number");return;}
    if (c->n_numbers==1) {if (speed_assign(slot,id,0)) page_pop();return;}
    struct speed_choice *choice=malloc(sizeof *choice);
    if (!choice) {shell_toast("Unavailable");return;}
    *choice=(struct speed_choice){.contact=*c,.slot=slot};
    page_t *p=page_push("Select number");
    if (!p) {free(choice);return;}
    p->ctx=choice;p->on_destroy=contact_page_destroy;p->on_key=speed_choice_key;
    lv_obj_t *list=page_list(p);
    for (int i=0;i<c->n_numbers;i++)
        list_item(p,list,LV_SYMBOL_CALL,c->numbers[i].number,speed_number_selected,(void *)(intptr_t)i);
    page_set_softkeys(p,"","Select","Back");
}
struct speed_remove {int slot,index;uint32_t id;};
static void speed_remove_saved(void *user)
{
    struct speed_remove expected=*(struct speed_remove *)user;
    free(user);
    if (importing) {shell_toast("Importing");return;}
    if (!reload()) return;
    int index=0;
    if (fc_speed_get(book,expected.slot,&index)!=expected.id || index!=expected.index) {
        shell_toast("Speed dial changed");return;
    }
    if (!fc_speed_clear(book,expected.slot) && save() && page_top()->on_show)
        page_top()->on_show(page_top());
}
static void speed_remove_option(void *user)
{
    int slot=(int)(intptr_t)user,index=0;
    if (!reload()) return;
    const fc_contact *c=speed_contact(slot,&index);
    if (!c) {shell_toast("Speed dial changed");return;}
    struct speed_remove *expected=malloc(sizeof *expected);
    if (!expected) {shell_toast("Unavailable");return;}
    *expected=(struct speed_remove){.slot=slot,.index=index,.id=c->id};
    page_confirm_choice("Remove speed dial?",c->name,"Remove",speed_remove_saved,free,expected,true);
}
static void speed_change_option(void *user) {if (reload()) speed_list((int)(intptr_t)user);}
static void speed_tile_selected(lv_event_t *event)
{
    void *user=lv_event_get_user_data(event);
    int slot=(int)(intptr_t)user,index=0;
    if (!reload()) return;
    if (!speed_contact(slot,&index)) {speed_list(slot);return;}
    static const struct page_option items[]={
        {LV_SYMBOL_EDIT,"Change",speed_change_option},{LV_SYMBOL_TRASH,"Remove",speed_remove_option}
    };
    page_options(items,2,user);
}
static void speed_grid_shown(page_t *p)
{
    lv_obj_t *focus=lv_group_get_focused(p->group);
    int selected=focus ? (int)lv_obj_get_index(focus):0;
    lv_obj_clean(p->root);
    if (!reload()) {
        page_empty(p->root,"Contacts unavailable");
        page_set_softkeys(p,"","","Back");
        return;
    }
    lv_obj_t *grid=page_grid(p,0,6);
    for (int slot=FC_SPEED_FIRST;slot<=FC_SPEED_LAST;slot++) {
        int index=0;
        const fc_contact *c=speed_contact(slot,&index);
        char digit[]={(char)('0'+slot),0};
        lv_obj_t *tile=page_grid_tile(p,grid,70,digit,c ? c->name:"Add",NULL);
        lv_obj_add_event_cb(tile,speed_tile_selected,LV_EVENT_CLICKED,(void *)(intptr_t)slot);
    }
    lv_group_focus_obj(lv_obj_get_child(grid,selected));
    page_set_softkeys(p,"","Select","Back");
}
void contacts_speed_settings(void)
{
    page_t *p=page_push("Speed dial");if (!p) return;
    p->grid_cols=3;
    p->on_show=speed_grid_shown;
    p->on_key=speed_choice_key;
    speed_grid_shown(p);
}
static void edit_save(page_t *p)
{
    if (importing) {shell_toast("Importing");return;}
    if (!book && !reload()) return;
    struct edit_contact *c=p->ctx;fc_contact value=c->value;
    const char *name=lv_textarea_get_text(c->name);
    int origin[FC_NUMBERS];unsigned kept=0;
    if (!name[0]) {shell_toast("Name required");return;}
    for (unsigned i=0;i<c->fields;i++) {
        const char *raw=lv_textarea_get_text(c->numbers[i]);
        if (!raw[0]) continue;
        if (fc_normalize_number(value.numbers[kept].number,sizeof value.numbers[kept].number,raw)) {
            shell_toast("Invalid number");return;
        }
        /* a number's place in the saved contact; a new contact (Add to contacts fills a number in) has none: fc_edit
         * refused its index as EINVAL, "Could not save contacts" */
        origin[kept]=c->value.id && i<c->value.n_numbers ? (int)i : -1;
        value.numbers[kept].type=i<c->value.n_numbers ? c->value.numbers[i].type : FC_MOBILE;
        kept++;
    }
    snprintf(value.name,sizeof value.name,"%s",name);
    value.n_numbers=(uint8_t)kept;
    snprintf(value.email,sizeof value.email,"%s",lv_textarea_get_text(c->email));
    const fc_contact *before=c->value.id ? &c->value : NULL;
    uint32_t id=fc_save_edit(book,before,&value,origin);
    if (!id && errno==ESTALE && reload()) id=fc_save_edit(book,before,&value,origin);
    if (!id) {
        shell_toast(errno==ESTALE ? "Contact changed" : errno==EBUSY ? "Contacts busy" : "Could not save contacts");
        return;
    }
    revision++;                 /* before the page under the editor is shown again: it names its rows anew */
    page_pop();shell_toast_outcome("Contact saved");
}
static void edit_ready(lv_event_t *event) {edit_save(lv_event_get_user_data(event));}
static lv_obj_t *editor_field(page_t *p,const char *label,bool numeric,unsigned max_len,const char *text)
{
    lv_obj_t *ta=page_field(p,label,numeric,max_len,text);
    if (numeric) page_phone_input(ta);
    lv_obj_add_event_cb(ta,edit_ready,LV_EVENT_READY,p);
    return ta;
}
static void editor_with(uint32_t id,const char *number)    /* id 0: a new contact, with NUMBER if one is given */
{
    if (importing) {shell_toast("Importing");return;}
    if (!book) book=fc_open(store());
    const fc_contact *existing=fc_get(book,id);
    if (id && !existing) {shell_toast("Contact unavailable");return;}
    struct edit_contact *c=calloc(1,sizeof *c);if (!c) {shell_toast("Memory unavailable");return;}
    if (existing) c->value=*existing;
    else if (number && number[0]) {
        snprintf(c->value.numbers[0].number,sizeof c->value.numbers[0].number,"%s",number);
        c->value.numbers[0].type=FC_MOBILE; c->value.n_numbers=1;
    }
    page_t *p=page_push(id ? "Edit contact":"New contact");if (!p) {free(c);return;}
    p->ctx=c;p->on_destroy=contact_page_destroy;
    c->name=editor_field(p,"Name",false,FC_NAME_MAX-1,c->value.name);
    c->fields=c->value.n_numbers<FC_NUMBERS ? c->value.n_numbers+1u : FC_NUMBERS;
    for (unsigned i=0;i<c->fields;i++) {
        char t=i<c->value.n_numbers ? c->value.numbers[i].type : 0;
        const char *label=!c->value.n_numbers ? "Number" : i>=c->value.n_numbers ? "Add number" : number_kind(t);
        c->numbers[i]=editor_field(p,label,true,FC_NUMBER_MAX-1,i<c->value.n_numbers ? c->value.numbers[i].number:"");
    }
    c->email=editor_field(p,"Email",false,FC_EMAIL_MAX-1,c->value.email);
    page_set_softkeys(p,"","Save","Back");
}
static void editor(page_t *parent,uint32_t id) {(void)parent;editor_with(id,NULL);}
/* A new contact holding NUMBER, from wherever a number appears (Call history). */
void contacts_new_number(const char *number) {editor_with(0,number);}
struct contact_detail {uint32_t id;fc_contact contact;};
static void call_contact(lv_event_t *e)
{
    const fc_number *number=lv_event_get_user_data(e);apps_dial_number(number->number);
}
static void delete_confirmed(void *user)
{
    if (importing) {shell_toast("Importing");return;}
    uint32_t id=(uint32_t)(uintptr_t)user;char path[PATH_MAX];photo_path(id,path,sizeof path);
    if (!fc_delete(book,id) && save()) {
        unlink(path);                                  /* its photo goes with it */
        page_pop();shell_toast_outcome("Contact deleted");   /* leave the deleted contact's page */
    }
}
static void option_delete(void *user)
{
    const fc_contact *c=fc_get(book,(uint32_t)(uintptr_t)user);
    page_confirm("Delete contact?",c ? c->name:"Contact","Delete",delete_confirmed,user);
}
static void detail_focused(lv_event_t *e)
{
    (void)e;page_set_softkeys(page_top(),"Options","Call","Back");
}
static void email_focused(lv_event_t *e)
{
    (void)e;page_set_softkeys(page_top(),"Options","","Back");       /* OK does nothing on the address */
}
static void option_edit(void *user) {editor(page_top(),(uint32_t)(uintptr_t)user);}
/* Options on a contact: Send message (to the focused number, or the first), Share, Edit, Set ringtone, Route to
 * voicemail, Delete. The menu owns a copy: the
 * page behind it may be rebuilt while it is open. */
struct detail_pick {uint32_t id;char number[FC_NUMBER_MAX];};
static void detail_option_message(void *user) {apps_message_number(((struct detail_pick *)user)->number);}
/* Share: the contact as a vCard attached to a new message (stock Contacts "Share"). The card is kept beside the
 * contacts store, one per contact, rewritten on each share: a draft that waits for it survives a reboot (/run would
 * not), the folder is not under Files, and it never grows past one card a contact. */
static void detail_option_share(void *user)
{
    const fc_contact *c=fc_get(book,((struct detail_pick *)user)->id);if (!c) {shell_toast("Contact unavailable");return;}
    char dir[PATH_MAX],path[PATH_MAX+80],name[FC_NAME_MAX];size_t n=0;
    snprintf(dir,sizeof dir,"%s",store());char *slash=strrchr(dir,'/');if (slash) *slash=0; else snprintf(dir,sizeof dir,".");
    for (const char *p=c->name;*p && n<sizeof name-1;p++) name[n++]=(*p=='/' || *p=='\\' || (unsigned char)*p<32) ? '_' : *p;
    name[n]=0;
    size_t used=strlen(dir);
    snprintf(dir+used,sizeof dir-used,"/shared-contacts");mkdir(dir,0700);
    used=strlen(dir);snprintf(dir+used,sizeof dir-used,"/%u",c->id);mkdir(dir,0700);
    snprintf(path,sizeof path,"%s/%s.vcf",dir,name[0] && strcmp(name,".") && strcmp(name,"..") ? name : "Contact");
    if (fc_export_contact_file(book,c->id,path)==1) apps_share_file(path); else shell_toast("Contact unavailable");
}
static void detail_option_edit(void *user) {option_edit((void *)(uintptr_t)((struct detail_pick *)user)->id);}
/* Set ringtone (stock FPContacts quickcontact menu_set_ring_tone): Default (the phone's ringtone), a tone, None.
 * The ring hook asks flip-contacts for the caller's tone. */
static bool contact_tone_chosen(unsigned index,void *user)
{
    uint32_t id=(uint32_t)(uintptr_t)user;
    if (!fc_get(book,id)) {shell_toast("Contact unavailable");return true;}
    int tone=!index ? 0 : index<=FLIP_TONES ? (int)index : FC_TONE_SILENT;
    if (fc_ringtone_set(book,id,tone)) {shell_toast("Could not save contacts");return false;}
    return save();                                     /* a failed save reloads the book: the old tone stays */
}
static void detail_option_ringtone(void *user)
{
    uint32_t id=((struct detail_pick *)user)->id;const fc_contact *c=fc_get(book,id);
    if (!c) {shell_toast("Contact unavailable");return;}
    int phone=settings_read_int("call_sound",1);char paths[FLIP_TONES+1][48];
    struct page_sound sounds[FLIP_TONES+2];
    snprintf(paths[0],sizeof paths[0],"/usr/share/flip/ringtones/%d.wav",phone);
    sounds[0]=(struct page_sound){"Default",phone>=1 && phone<=FLIP_TONES ? paths[0] : NULL};
    for (unsigned tone=1;tone<=FLIP_TONES;tone++) {
        snprintf(paths[tone],sizeof paths[0],"/usr/share/flip/ringtones/%u.wav",tone);
        sounds[tone]=(struct page_sound){flip_tone_names[tone-1],paths[tone]};
    }
    sounds[FLIP_TONES+1]=(struct page_sound){"None",NULL};
    unsigned selected=c->ringtone==FC_TONE_SILENT ? FLIP_TONES+1 : c->ringtone<=FLIP_TONES ? c->ringtone : 0;
    page_sound_picker("Ringtone",sounds,FLIP_TONES+2,selected,contact_tone_chosen,(void *)(uintptr_t)id);
}
/* stock FPContacts menu_redirect_calls_to_vm / menu_unredirect_calls_to_vm */
static void detail_option_voicemail(void *user)
{
    uint32_t id=((struct detail_pick *)user)->id;const fc_contact *c=fc_get(book,id);
    if (!c) {shell_toast("Contact unavailable");return;}
    if (fc_voicemail_set(book,id,!c->voicemail)) {shell_toast("Could not save contacts");return;}
    save();                                            /* a failed save reloads the book: the old routing stays */
}
static void detail_shown(page_t *p);
/* stock FPContacts removePhoto */
static void detail_option_photo_remove(void *user)
{
    char path[PATH_MAX];photo_path(((struct detail_pick *)user)->id,path,sizeof path);
    if (unlink(path) && errno!=ENOENT) {shell_toast("Couldn't save contact photo changes");return;}
    page_t *top=page_top();if (top && top->on_show==detail_shown) detail_shown(top);
}
static void detail_option_delete(void *user) {option_delete((void *)(uintptr_t)((struct detail_pick *)user)->id);}
static void detail_options(page_t *parent)
{
    struct contact_detail *context=parent->ctx;
    struct detail_pick *pick=calloc(1,sizeof *pick);if (!pick) {shell_toast("Memory unavailable");return;}
    pick->id=context->id;
    lv_obj_t *row=lv_group_get_focused(parent->group);
    const fc_number *number=row && lv_obj_get_parent(row)==parent->list ? lv_obj_get_user_data(row) :
                            context->contact.n_numbers ? &context->contact.numbers[0] : NULL;
    if (number) snprintf(pick->number,sizeof pick->number,"%s",number->number);
    struct page_option items[7];unsigned n=0;
    if (pick->number[0]) items[n++]=(struct page_option){LV_SYMBOL_ENVELOPE,"Send message",detail_option_message};
    items[n++]=(struct page_option){LV_SYMBOL_UPLOAD,"Share",detail_option_share};
    items[n++]=(struct page_option){LV_SYMBOL_EDIT,"Edit",detail_option_edit};
    items[n++]=(struct page_option){LV_SYMBOL_BELL,"Set ringtone",detail_option_ringtone};
    if (context->contact.n_numbers) {
        const fc_contact *saved=fc_get(book,context->id);
        items[n++]=(struct page_option){LV_SYMBOL_CALL,saved && saved->voicemail ? "Unroute to voicemail" : "Route to voicemail",
                                        detail_option_voicemail};
    }
    char path[PATH_MAX];photo_path(pick->id,path,sizeof path);
    if (!access(path,F_OK)) items[n++]=(struct page_option){LV_SYMBOL_IMAGE,"Remove photo",detail_option_photo_remove};
    items[n++]=(struct page_option){LV_SYMBOL_TRASH,"Delete",detail_option_delete};
    page_options_owned(items,n,pick,free);
}
static void detail_shown(page_t *p)
{
    struct contact_detail *context=p->ctx;
    const fc_contact *saved=fc_get(book,context->id);
    if (!saved) {page_pop();return;}
    context->contact=*saved;const fc_contact *c=&context->contact;
    lv_obj_clean(p->root);
    char path[PATH_MAX];photo_path(c->id,path,sizeof path);
    page_photo(p->root,path,PHOTO_SIDE,true);
    page_text_role(page_label(p->root,c->name,&lv_font_montserrat_20),PAGE_TEXT_INSET);
    lv_obj_t *list=page_list(p);
    for (unsigned i=0;i<c->n_numbers;i++) {
        lv_obj_t *text,*kind;                                    /* the number, and under it what it is */
        lv_obj_t *row=page_setting_row(p,list,LV_SYMBOL_CALL,c->numbers[i].number,false,&text,&kind,NULL);
        lv_label_set_text(kind,number_kind(c->numbers[i].type));
        page_add_focusable(p,row);lv_obj_add_event_cb(row,call_contact,LV_EVENT_CLICKED,(void *)&c->numbers[i]);
        lv_obj_set_user_data(row,(void *)&c->numbers[i]);
        lv_obj_add_event_cb(row,detail_focused,LV_EVENT_FOCUSED,NULL);
    }
    if (c->email[0]) {      /* the same row, to read: nothing opens an address. It takes the focus so that Down
                             * reaches it: after several numbers it lies below the page */
        lv_obj_t *text,*kind;
        lv_obj_t *row=page_setting_row(p,list,LV_SYMBOL_ENVELOPE,c->email,false,&text,&kind,NULL);lv_label_set_text(kind,"Email");
        page_add_focusable(p,row);lv_obj_add_event_cb(row,email_focused,LV_EVENT_FOCUSED,NULL);
    }
    page_set_softkeys(p,"Options",c->n_numbers ? "Call":"", "Back");
}
static bool detail_key(page_t *p,int code)
{
    if (code!=K_CALL) return false;
    struct contact_detail *c=p->ctx;
    if (!c->contact.n_numbers) return true;
    lv_obj_t *row=lv_group_get_focused(p->group);
    const fc_number *number=row && lv_obj_get_parent(row)==p->list ? lv_obj_get_user_data(row):NULL;
    apps_dial_number((number ? number:&c->contact.numbers[0])->number);
    return true;
}
static void detail(uint32_t id)
{
    struct contact_detail *c=calloc(1,sizeof *c);if (!c) return;c->id=id;
    page_t *p=page_push("Contact");if (!p) {free(c);return;}
    p->ctx=c;p->on_destroy=contact_page_destroy;p->on_show=detail_shown;p->on_left=detail_options;p->on_key=detail_key;
    detail_shown(p);
}

struct import_context {
    page_t *page;lv_obj_t *label;unsigned refs;bool ready,writing;
    char path[PATH_MAX];struct stat fingerprint;
};
static void import_release(struct import_context *c) {if (!--c->refs) free(c);}
static void import_destroy(page_t *p)
{
    struct import_context *c=p->ctx;c->page=NULL;
    if (!c->writing) job_cancel_user(c);
    import_release(c);
}
static void imported(int status,const char *out,void *user)
{
    struct import_context *c=user;importing=false;
    int added,total;bool ok=!status && sscanf(out,"%d imported, %d contacts",&added,&total)==2;
    if (ok) {
        reload();c->writing=false;c->ready=false;
        char text[64];snprintf(text,sizeof text,"%d added",added);shell_toast_outcome(text);
        if (c->page && page_top()==c->page) page_pop();
        else if (c->page) {lv_label_set_text(c->label,text);page_set_softkeys(c->page,"","","Back");}
    } else if (c->page) {
        c->writing=false;lv_label_set_text(c->label,"Import failed");page_set_softkeys(c->page,"","","Back");
    } else shell_toast_outcome("Import failed");
    import_release(c);
}
static void import_confirm(page_t *p)
{
    struct import_context *c=p->ctx;struct stat current;
    if (!c->ready || c->writing || importing) return;
    if (stat(c->path,&current) || current.st_dev!=c->fingerprint.st_dev || current.st_ino!=c->fingerprint.st_ino ||
        current.st_size!=c->fingerprint.st_size || current.st_mtim.tv_sec!=c->fingerprint.st_mtim.tv_sec || current.st_mtim.tv_nsec!=c->fingerprint.st_mtim.tv_nsec) {
        shell_toast_outcome("File changed");page_pop();return;
    }
    c->writing=true;importing=true;c->refs++;lv_label_set_text(c->label,"Importing");page_set_softkeys(p,"","","Back");
    const char *argv[]={"flip-contacts","import",c->path,NULL};job_run_argv(argv,imported,c,true);
}
static bool import_key(page_t *p,int code) {if (code==K_OK) {import_confirm(p);return true;}return false;}
static void previewed(int status,const char *out,void *user)
{
    struct import_context *c=user;
    if (c->page) {
        int cards,added,already;
        if (!status && sscanf(out,"%d cards: %d new, %d already saved",&cards,&added,&already)==3 && cards>0) {
            char text[128];snprintf(text,sizeof text,"%d contacts\n%d already saved",cards,already);
            lv_label_set_text(c->label,text);c->ready=true;page_set_softkeys(c->page,"","Import","Cancel");
        } else {
            lv_label_set_text(c->label,status ? "Contacts unavailable":"No contacts in this file");
            page_set_softkeys(c->page,"","","Back");
        }
    }
    import_release(c);
}
void contacts_import(const char *path)
{
    if (importing) {shell_toast("Importing");return;}
    struct import_context *c=calloc(1,sizeof *c);if (!c) return;
    if (strlen(path)>=sizeof c->path || stat(path,&c->fingerprint) || !S_ISREG(c->fingerprint.st_mode)) {
        free(c);shell_toast("File unavailable");return;
    }
    strcpy(c->path,path);c->refs=1;c->page=page_push("Import contacts");
    if (!c->page) {free(c);return;}
    c->page->ctx=c;c->page->on_destroy=import_destroy;c->page->on_key=import_key;c->page->on_right=back;
    c->label=page_dialog_text(c->page,NULL);page_set_softkeys(c->page,"","","Cancel");c->refs++;
    const char *argv[]={"flip-contacts","preview",c->path,NULL};job_run_argv(argv,previewed,c,true);
}

/* ---------------------------------------------------------------- stock Gallery "Set as contact photo" */
static char photo_source[PATH_MAX];
static void photo_set_done(int status,const char *output,void *user)
{
    (void)output;(void)user;
    if (status) shell_toast("Couldn't save contact photo changes");    /* stock contactPhotoSavedErrorToast */
}
static void photo_picked(uint32_t id,intptr_t arg)
{
    (void)arg;char contact[16];snprintf(contact,sizeof contact,"%u",id);
    const char *argv[]={"flip-media","contact-photo",photo_source,contact,NULL};
    page_pop();                                        /* back to the photo while it is made */
    job_run_argv(argv,photo_set_done,NULL,true);
}
void contacts_photo_choose(void *path)                /* an Options action: the path of the photo shown */
{
    const char *photo=path;
    if (!photo || !photo[0] || strlen(photo)>=sizeof photo_source) {shell_toast("Image unavailable");return;}
    snprintf(photo_source,sizeof photo_source,"%s",photo);
    if (reload()) open_list("Choose a contact",photo_picked,0);       /* stock contactPickerActivityTitle */
}
